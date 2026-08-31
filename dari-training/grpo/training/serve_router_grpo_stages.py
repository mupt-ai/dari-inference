"""Serve saved GRPO stage adapters and a small results dashboard."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
from typing import Any


MAX_BODY_BYTES = 8 * 1024 * 1024
MAX_PROMPT_CHARS = 200_000


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--max-prompt-tokens", type=int, default=65_536)
    parser.add_argument("--temperature", type=float, default=1.0)
    return parser.parse_args()


@dataclass(frozen=True)
class Probe:
    probe_id: str
    label: str
    messages: list[dict[str, Any]]
    actions: list[str]
    slots: list[dict[str, Any]]


class StageRuntime:
    def __init__(self, args: argparse.Namespace) -> None:
        from model_family import model_family_for

        self.args = args
        self.manifest_path = Path(args.manifest).resolve()
        self.root = self.manifest_path.parent
        self.manifest = json.loads(self.manifest_path.read_text())
        stages = self.manifest.get("stages")
        if not isinstance(stages, list) or not stages:
            raise ValueError("manifest stages must be a non-empty list")

        self.stages: dict[str, dict[str, Any]] = {}
        self.adapter_names: dict[str, str] = {}
        for stage in stages:
            if not isinstance(stage, dict):
                raise ValueError("every manifest stage must be an object")
            stage_id = required_string(stage.get("id"), "stage id")
            if stage_id in self.stages:
                raise ValueError(f"duplicate stage id: {stage_id}")
            checkpoint = self.resolve(required_string(stage.get("checkpoint"), "stage checkpoint"))
            if not (checkpoint / "adapter_model.safetensors").is_file():
                raise ValueError(f"stage {stage_id} is missing adapter_model.safetensors")
            if not (checkpoint / "adapter_config.json").is_file():
                raise ValueError(f"stage {stage_id} is missing adapter_config.json")
            stage["checkpointLabel"] = checkpoint.name
            stage.pop("checkpoint", None)
            result_file = stage.pop("resultFile", None)
            if result_file is not None:
                stage["verdict"] = json.loads(self.resolve(required_string(result_file, "result file")).read_text())
            self.stages[stage_id] = stage

        first = stages[0]
        first_id = required_string(first.get("id"), "stage id")
        self.default_stage_id = required_string(
            self.manifest.get("defaultStageId", first_id),
            "defaultStageId",
        )
        if self.default_stage_id not in self.stages:
            raise ValueError(f"unknown default stage: {self.default_stage_id}")
        first_checkpoint = self.resolve_checkpoint(first_id)
        model_path = str(self.resolve(required_string(self.manifest.get("model"), "model")))
        reasoning_strength = self.manifest.get("reasoningStrength")
        print(f"loading shared base and {first_id} on GPU1", flush=True)
        self.family = model_family_for(model_path, reasoning_strength)
        self.tokenizer, self.model = self.family.load(
            model_path,
            str(first_checkpoint),
            trainable=False,
            lora_r=32,
            lora_alpha=64,
        )
        self.adapter_names[first_id] = "default"
        for stage in stages[1:]:
            stage_id = required_string(stage.get("id"), "stage id")
            adapter_name = f"stage_{stage_id.replace('-', '_')}"
            print(f"loading adapter {stage_id}", flush=True)
            self.model.load_adapter(
                str(self.resolve_checkpoint(stage_id)),
                adapter_name=adapter_name,
                is_trainable=False,
                low_cpu_mem_usage=True,
            )
            self.adapter_names[stage_id] = adapter_name
        self.model.eval()
        self.device = next(self.model.parameters()).device
        self.lock = threading.Lock()
        self.probes = self.load_probes(self.manifest.get("probes"))
        print(
            f"ready on {self.device}; stages={list(self.stages)}; probes={list(self.probes)}",
            flush=True,
        )

    def resolve(self, value: str) -> Path:
        path = Path(value)
        return path if path.is_absolute() else (self.root / path).resolve()

    def resolve_checkpoint(self, stage_id: str) -> Path:
        raw_manifest = json.loads(self.manifest_path.read_text())
        for stage in raw_manifest["stages"]:
            if stage.get("id") == stage_id:
                return self.resolve(required_string(stage.get("checkpoint"), "stage checkpoint"))
        raise ValueError(f"unknown stage: {stage_id}")

    def load_probes(self, value: Any) -> dict[str, Probe]:
        if not isinstance(value, list) or not value:
            raise ValueError("manifest probes must be a non-empty list")
        probes: dict[str, Probe] = {}
        for item in value:
            if not isinstance(item, dict):
                raise ValueError("every probe must be an object")
            probe_id = required_string(item.get("id"), "probe id")
            label = required_string(item.get("label"), "probe label")
            artifact = json.loads(
                self.resolve(required_string(item.get("artifactFile"), "probe artifact file")).read_text()
            )
            anonymous = required_object(artifact.get("anonymousState"), "anonymousState")
            policy_prompt = required_object(anonymous.get("policyPrompt"), "policyPrompt")
            messages = required_messages(policy_prompt.get("messages"))
            actions = required_actions(policy_prompt.get("actions"))
            permutation = required_object(anonymous.get("actionPermutation"), "actionPermutation")
            slots = required_slots(permutation.get("slots"))
            slot_actions = [required_string(slot.get("action"), "slot action") for slot in slots]
            if actions != slot_actions:
                raise ValueError("policy prompt actions do not match action permutation slots")
            if probe_id in probes:
                raise ValueError(f"duplicate probe id: {probe_id}")
            probes[probe_id] = Probe(probe_id, label, messages, actions, slots)
        return probes

    def state(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "kind": "grpo_stage_dashboard_state",
            "title": self.manifest.get("title", "GRPO Stage Lab"),
            "model": self.manifest.get("modelLabel", "Qwen/Qwen3.6-35B-A3B"),
            "gpu": self.manifest.get("gpuLabel", "NVIDIA H100 80GB / GPU1"),
            "defaultStageId": self.default_stage_id,
            "baselines": self.manifest.get("baselines", []),
            "stages": list(self.stages.values()),
            "probes": [
                {
                    "id": probe.probe_id,
                    "label": probe.label,
                    "slots": probe.slots,
                }
                for probe in self.probes.values()
            ],
        }

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "device": str(self.device),
            "stageCount": len(self.stages),
            "stages": list(self.stages),
        }

    def sample(self, body: dict[str, Any]) -> dict[str, Any]:
        stage_id = required_string(body.get("stageId"), "stageId")
        if stage_id not in self.stages:
            raise ValueError(f"unknown stage: {stage_id}")
        probe_id = required_string(body.get("probeId"), "probeId")
        probe = self.probes.get(probe_id)
        if probe is None:
            raise ValueError(f"unknown probe: {probe_id}")
        seed = required_seed(body.get("seed", 7))
        return self.run_sample(
            stage_id,
            probe,
            probe.messages,
            seed,
            kind="grpo_stage_sample",
            metadata={"probeId": probe_id},
        )

    def route(self, body: dict[str, Any]) -> dict[str, Any]:
        stage_id = required_string(body.get("stageId"), "stageId")
        if stage_id not in self.stages:
            raise ValueError(f"unknown stage: {stage_id}")
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must be a non-empty string")
        if len(prompt) > MAX_PROMPT_CHARS:
            raise ValueError(f"prompt must be at most {MAX_PROMPT_CHARS} characters")
        template_id = body.get("templateId")
        if template_id is None:
            template_id = next(iter(self.probes))
        template_id = required_string(template_id, "templateId")
        probe = self.probes.get(template_id)
        if probe is None:
            raise ValueError(f"unknown route template: {template_id}")
        seed = required_seed(body.get("seed", 7))
        messages = generic_selector_messages(probe.messages, prompt)
        return self.run_sample(
            stage_id,
            probe,
            messages,
            seed,
            kind="grpo_stage_route",
            metadata={
                "templateId": template_id,
                "promptCharCount": len(prompt),
            },
        )

    def run_sample(
        self,
        stage_id: str,
        probe: Probe,
        messages: list[dict[str, Any]],
        seed: int,
        *,
        kind: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        from router_grpo import ActionSampleRequest, sample_constrained_actions

        started = time.perf_counter()
        with self.lock:
            self.model.set_adapter(self.adapter_names[stage_id])
            self.model.eval()
            sampled = sample_constrained_actions(
                self.model,
                self.tokenizer,
                self.family,
                [ActionSampleRequest(messages, probe.actions, seed)],
                self.args.temperature,
                self.args.max_prompt_tokens,
            )[0]
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        action = required_string(json.loads(sampled.completion).get("action"), "sampled action")
        slot = next((slot for slot in probe.slots if slot.get("action") == action), None)
        if slot is None:
            raise RuntimeError(f"sampled action {action} is missing from probe slots")
        return {
            "schemaVersion": 1,
            "kind": kind,
            "stageId": stage_id,
            "policyVersion": self.stages[stage_id].get("policyVersion"),
            "checkpointLabel": self.stages[stage_id].get("checkpointLabel"),
            "seed": seed,
            "action": action,
            "candidate": slot.get("candidate"),
            "completion": sampled.completion,
            "actionLogprob": sum(sampled.token_logprobs),
            "latencyMs": elapsed_ms,
            **metadata,
        }


class Handler(BaseHTTPRequestHandler):
    runtime: StageRuntime

    def log_message(self, format: str, *args: Any) -> None:
        print(f"stage-dashboard {self.client_address[0]} {format % args}", flush=True)

    def do_GET(self) -> None:
        if self.path == "/":
            self.write_bytes(200, "text/html; charset=utf-8", PAGE.encode())
            return
        if self.path == "/api/state":
            self.write_json(200, self.runtime.state())
            return
        if self.path == "/api/health":
            self.write_json(200, self.runtime.health())
            return
        self.write_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path not in {"/api/route", "/api/sample"}:
            self.write_json(404, {"error": "not found"})
            return
        try:
            body = self.read_json()
            result = self.runtime.route(body) if self.path == "/api/route" else self.runtime.sample(body)
            self.write_json(200, result)
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            self.write_json(400, {"error": str(error)})
        except Exception as error:
            self.write_json(500, {"error": f"{type(error).__name__}: {error}"})

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("content-length", "0"))
        if length <= 0 or length > MAX_BODY_BYTES:
            raise ValueError("request body is empty or too large")
        value = json.loads(self.rfile.read(length))
        if not isinstance(value, dict):
            raise ValueError("request body must be an object")
        return value

    def write_json(self, status: int, value: dict[str, Any]) -> None:
        self.write_bytes(status, "application/json", json.dumps(value).encode())

    def write_bytes(self, status: int, content_type: str, value: bytes) -> None:
        self.send_response(status)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(value)))
        self.send_header("cache-control", "no-store")
        self.end_headers()
        self.wfile.write(value)


def required_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def required_object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def required_messages(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value or any(not isinstance(item, dict) for item in value):
        raise ValueError("selector messages must be a non-empty list of objects")
    return value


def required_slots(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) < 2 or any(not isinstance(item, dict) for item in value):
        raise ValueError("action permutation slots must contain at least two objects")
    return value


def required_actions(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) < 2 or any(not isinstance(item, str) for item in value):
        raise ValueError("policy prompt actions must contain at least two strings")
    return value


def required_seed(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError("seed must be a non-negative integer")
    return value


def generic_selector_messages(
    template_messages: list[dict[str, Any]],
    prompt: str,
) -> list[dict[str, Any]]:
    messages = required_messages(template_messages)
    payload_index = next(
        (
            index
            for index in range(len(messages) - 1, -1, -1)
            if messages[index].get("role") == "user"
        ),
        None,
    )
    if payload_index is None:
        raise ValueError("route template is missing its selector payload")
    payload_content = messages[payload_index].get("content")
    if not isinstance(payload_content, str):
        raise ValueError("route template selector payload must be JSON text")
    payload = required_object(json.loads(payload_content), "route template selector payload")
    payload["messages"] = [{"role": "user", "content": prompt}]
    payload["previous_action"] = None
    result = [dict(message) for message in messages]
    result[payload_index] = {
        **result[payload_index],
        "content": json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
    }
    return result


PAGE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GRPO Stage Lab</title><style>
:root{color-scheme:dark;--bg:#090a0a;--panel:#111313;--panel2:#171a19;--line:#2a2e2c;--text:#f0f2ef;--muted:#8b928e;--lime:#d7ff64;--red:#ff6f61;--blue:#65a9ff;--amber:#ffc857}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace}button,select,input,textarea{font:inherit}
main{max-width:1220px;margin:auto;padding:26px 18px 64px}header{display:flex;justify-content:space-between;gap:20px;align-items:end;border-bottom:1px solid var(--line);padding-bottom:18px}
h1{font-size:24px;letter-spacing:-.7px;margin:0}.eyebrow,.label{text-transform:uppercase;letter-spacing:.1em;font-size:10px;color:var(--muted)}.status{display:flex;align-items:center;gap:7px;color:var(--muted)}.dot{width:8px;height:8px;border-radius:50%;background:var(--lime);box-shadow:0 0 12px #d7ff6477}
.picker{min-width:250px}.picker select,select,input,textarea{width:100%;background:#0c0e0d;border:1px solid var(--line);color:var(--text);padding:9px}.stage-meta{color:var(--muted);font-size:11px;margin-top:5px}
.grid{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(320px,.6fr);gap:16px;margin-top:16px}.panel{border:1px solid var(--line);background:var(--panel);padding:16px}.panel h2{font-size:14px;margin:0 0 14px}
.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}.metric{background:var(--panel2);border:1px solid var(--line);padding:12px;min-height:86px}.metric .value{font-size:23px;letter-spacing:-1px;margin-top:7px}.metric .sub{font-size:11px;color:var(--muted);margin-top:2px}
.verdict{margin-top:12px;padding:11px;border-left:3px solid var(--amber);background:#ffc8570d}.verdict.good{border-color:var(--lime)}.verdict.bad{border-color:var(--red)}
.bars{display:grid;gap:10px}.bar-head{display:flex;justify-content:space-between;font-size:12px}.track{height:9px;background:#272a29;margin-top:4px}.bar{height:100%;background:#727a75}.bar.selected{background:var(--lime)}
.tasks{margin-top:16px}.task{display:grid;grid-template-columns:28px minmax(0,1fr) 60px 70px;gap:8px;align-items:center;padding:9px 0;border-top:1px solid var(--line);font-size:12px}.pass{color:var(--lime)}.fail{color:var(--red)}.task-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.muted{color:var(--muted)}
.route-input{min-height:150px;resize:vertical;margin:12px 0}.probe-controls{display:grid;grid-template-columns:1fr 100px;gap:8px;margin:12px 0}.run{width:100%;border:1px solid var(--lime);background:var(--lime);color:#0b0c0c;font-weight:800;padding:10px;cursor:pointer}.run.secondary{margin-top:8px;border-color:var(--line);background:var(--panel2);color:var(--text)}.run:disabled{opacity:.45;cursor:wait}.sample{min-height:145px;background:#0c0e0d;border:1px solid var(--line);padding:12px;margin-top:10px}.sample-choice{font-size:16px;color:var(--lime);margin:8px 0;word-break:break-word}.slots{max-height:280px;overflow:auto;margin-top:12px}.slot{display:grid;grid-template-columns:24px 1fr auto;gap:7px;padding:6px 0;border-top:1px solid #242725;font-size:11px}.slot.hit{color:var(--lime)}details{margin-top:14px;border-top:1px solid var(--line);padding-top:10px}summary{cursor:pointer;color:var(--muted);font-size:11px}
.loading{padding:80px 0;text-align:center;color:var(--muted)}@media(max-width:850px){header{align-items:stretch;flex-direction:column}.picker{min-width:0}.grid{grid-template-columns:1fr}.metrics{grid-template-columns:repeat(2,1fr)}}
</style></head><body><main><header><div><div class="eyebrow">Dari Router Experiment</div><h1>GRPO Stage Lab</h1><div class="status"><span class="dot"></span><span id="hardware">loading GPU1…</span></div></div><div class="picker"><div class="label">Stage Model</div><select id="stage"></select><div class="stage-meta" id="stageMeta"></div></div></header>
<div id="app" class="loading">Loading stage results…</div></main><script>
let state,stage,selectedAction=null;const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));const pct=n=>`${(Number(n)*100).toFixed(1)}%`;const usd=n=>`$${Number(n).toFixed(2)}`;
async function init(){state=await fetch('/api/state').then(r=>r.json());document.getElementById('hardware').textContent=`${state.model} · ${state.gpu}`;const select=document.getElementById('stage');for(const item of state.stages){const option=document.createElement('option');option.value=item.id;option.textContent=`${item.label} · v${item.policyVersion}`;select.append(option)}select.onchange=()=>{selectedAction=null;render()};select.value=state.defaultStageId??state.stages.at(-1).id;render()}
function metric(label,value,sub=''){return `<div class="metric"><div class="label">${label}</div><div class="value">${value}</div><div class="sub">${sub}</div></div>`}
function render(){stage=state.stages.find(x=>x.id===document.getElementById('stage').value);const v=stage.verdict;document.getElementById('stageMeta').textContent=`${stage.checkpointLabel} · ${stage.statusLabel}`;const solve=v?`${v.passedCount}/${v.frozenTaskCount}`:`${stage.progress.completedGroups}/${stage.progress.totalGroups}`;const solveSub=v?'frozen heldout tasks':'training groups completed · heldout pending';const share=v?v.routingMix.preferredTurnShare:stage.progress.preferredTurnShare;const turns=v?v.routingMix.selectedTurnCount:stage.progress.selectedTurnCount;const cost=v?v.learnedProviderCostUsd:stage.progress.providerCostUsd;const audit=v?(v.fixedPolicy.passed?'PASS':'FAIL'):'PENDING';const quality=v?(v.quality.passed?'Strict target passed':`Needs 10/10 to beat Fable`):'Official heldout runs after Phase 4';const klass=v?(v.success?'good':'bad'):'';
document.getElementById('app').className='';document.getElementById('app').innerHTML=`<div class="grid"><section><div class="panel"><h2>${esc(stage.label)} Results</h2><div class="metrics">${metric(v?'Heldout Solve':'Training Progress',solve,solveSub)}${metric('GLM + Flash',pct(share),`${turns} routed turns`)}${metric(v?'Eval Cost':'Phase Cost',usd(cost),'model-provider spend')}${metric('Fixed Policy',audit,v?'no checkpoint drift':'not evaluated yet')}</div><div class="verdict ${klass}">${quality}</div><div class="tasks" id="tasks"></div></div><div class="panel" style="margin-top:16px"><h2>Frozen Baseline Comparison</h2><div class="bars" id="bars"></div></div></section><aside class="panel"><h2>Route Any Request</h2><div class="muted">Paste a coding task. The stage model on GPU1 will pick a production model and reasoning level.</div><textarea class="route-input" id="prompt" maxlength="200000" placeholder="e.g. Debug why this distributed Go worker deadlocks under load..."></textarea><div class="probe-controls"><span></span><input id="seed" type="number" min="0" value="7" aria-label="Seed"></div><button class="run" id="route">PICK MODEL</button><div class="sample" id="sample"><span class="muted">Enter a request and pick a model.</span></div><div class="slots" id="slots"></div><details><summary>Run Saved Benchmark Probe</summary><select id="probe" style="margin-top:10px"></select><button class="run secondary" id="runSaved">RUN SAVED PROBE</button></details></aside></div>`;
renderTasks(v?.results??[]);renderBars(v);renderProbe();}
function renderTasks(tasks){const root=document.getElementById('tasks');if(!tasks.length){root.innerHTML='<div class="muted" style="padding-top:14px">No frozen heldout evaluation for this checkpoint yet.</div>';return}root.innerHTML='<div class="label" style="margin:15px 0 5px">Heldout Tasks</div>'+tasks.map(t=>`<div class="task"><span class="${t.passed?'pass':'fail'}">${t.passed?'✓':'×'}</span><span class="task-name">${esc(t.instanceId)}</span><span class="muted">${t.turns} turns</span><span>${usd(t.costUsd)}</span></div>`).join('')}
function renderBars(v){const rows=[...state.baselines.map(x=>({label:x.label,rate:x.solveRate})),{label:stage.label,rate:v?.solveRate??0,selected:true,pending:!v}];document.getElementById('bars').innerHTML=rows.map(x=>`<div><div class="bar-head"><span>${esc(x.label)}</span><span>${x.pending?'pending':pct(x.rate)}</span></div><div class="track"><div class="bar ${x.selected?'selected':''}" style="width:${x.rate*100}%"></div></div></div>`).join('')}
function renderProbe(){const probe=document.getElementById('probe');for(const item of state.probes){const option=document.createElement('option');option.value=item.id;option.textContent=item.label;probe.append(option)}probe.onchange=renderSlots;document.getElementById('route').onclick=runRoute;document.getElementById('runSaved').onclick=runProbe;renderSlots()}
function renderSlots(){const p=state.probes.find(x=>x.id===document.getElementById('probe').value);document.getElementById('slots').innerHTML=p.slots.map(s=>`<div class="slot ${s.action===selectedAction?'hit':''}"><b>${esc(s.action)}</b><span>${esc(s.candidate.model)}</span><span>${esc(s.candidate.reasoningEffort)}</span></div>`).join('')}
function seed(){return Number(document.getElementById('seed').value)}
async function runRoute(){const prompt=document.getElementById('prompt').value;if(!prompt.trim()){document.getElementById('sample').innerHTML='<span class="fail">Enter a request first.</span>';return}await runRequest(document.getElementById('route'),'/api/route',{stageId:stage.id,templateId:document.getElementById('probe').value,prompt,seed:seed()})}
async function runProbe(){await runRequest(document.getElementById('runSaved'),'/api/sample',{stageId:stage.id,probeId:document.getElementById('probe').value,seed:seed()})}
async function runRequest(button,path,body){const out=document.getElementById('sample');button.disabled=true;out.innerHTML='<span class="muted">Routing on GPU1…</span>';try{const response=await fetch(path,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)});const data=await response.json();if(!response.ok)throw new Error(data.error||`HTTP ${response.status}`);selectedAction=data.action;out.innerHTML=`<div class="label">Selected Action ${esc(data.action)}</div><div class="sample-choice">${esc(data.candidate.model)} · ${esc(data.candidate.reasoningEffort)}</div><div class="muted">${esc(data.checkpointLabel)} · seed ${data.seed} · ${(data.latencyMs/1000).toFixed(1)}s · log p ${Number(data.actionLogprob).toFixed(3)}</div>`;renderSlots()}catch(error){out.innerHTML=`<span class="fail">${esc(error.message)}</span>`}finally{button.disabled=false}}
init().catch(error=>{document.getElementById('app').textContent=error.message});
</script></body></html>'''


def main() -> None:
    import torch

    if not torch.cuda.is_available():
        raise SystemExit("GRPO stage serving requires CUDA")
    args = parse_args()
    Handler.runtime = StageRuntime(args)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(json.dumps({"kind": "grpo_stage_dashboard_started", **Handler.runtime.health()}), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
