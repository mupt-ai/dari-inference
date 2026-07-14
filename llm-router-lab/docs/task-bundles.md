# Task bundles

A task bundle is the provider-independent input to the generic collector. It
contains a repository checkout, an agent prompt, a verifier, and the sandbox
runtime needed to execute them.

```text
my-task/
├── task-bundle.json
├── repo/
├── prompt.md
└── verify.sh
```

SWE-bench is an adapter that generates this same contract. Use a custom bundle
when collecting another benchmark or your own task suite.

## Manifest format

`task-bundle.json` names the other files and the container environment:

```json
{
  "schemaVersion": 1,
  "id": "example-task-001",
  "repoDir": "repo",
  "promptFile": "prompt.md",
  "verifyFile": "verify.sh",
  "runtime": {
    "image": "ghcr.io/example/project-eval:latest",
    "workdir": "/workspace"
  }
}
```

The contract has a few deliberate constraints:

- `id` must be unique within a batch.
- `repoDir`, `promptFile`, and `verifyFile` must be relative to the manifest and
  resolve inside the bundle directory.
- The manifest, prompt, and verifier must be outside `repoDir`. This prevents
  judge-only files from being exposed inside the mutable repository checkout.
- `runtime.workdir` must be an absolute path. The repository is uploaded there
  and the agent works there.
- `runtime.image` must already contain the dependencies needed by the task and
  verifier. Task bundles do not run setup commands.

The verifier is installed as `/eval.sh` only for final grading and is run as
`/bin/bash /eval.sh` with `runtime.workdir` as the sandbox working directory. It
can inspect the final repository filesystem. Generic grading uses only the exit
code—zero means pass and nonzero means fail—while stdout and stderr are retained
as debug evidence. The default generic verifier timeout is 120 seconds. A
sandbox timeout or execution failure is a verifier error, not an authoritative
task failure.

## Collect a custom bundle

Collect the baseline first:

```bash
bun run collect:sandbox-baselines -- \
  --task-bundle tasks/example-task-001/task-bundle.json \
  --best-model fireworks/deepseek-v4-pro:high \
  --max-turns 50 \
  --out-dir runs/example-collection
```

Then collect candidate-owned suffixes. Model order is the order in which you
prefer passing configs, typically cheapest/weakest first:

```bash
bun run collect:sandbox-forks -- \
  --run-dir runs/example-collection \
  --models fireworks/deepseek-v4-flash:high,fireworks/deepseek-v4-pro:high \
  --sandbox-concurrency 4
```

The generic commands support the same resume, progress, sampling, and debug
behavior as the SWE-bench wrappers. Use `--task-id` or `--task-ids-file` to
narrow generic fork collection.

### Collect multiple bundles

Repeat `--task-bundle`, pass a comma-separated list, or use `--tasks-file`.
A tasks file can contain one bundle path per line:

```text
tasks/example-task-001/task-bundle.json
tasks/example-task-002/task-bundle.json
```

Paths in a tasks file are resolved relative to that file. JSONL rows are also
accepted when the path is stored under `taskBundle`, `bundlePath`, or `path`:

```json
{"taskBundle":"tasks/example-task-001/task-bundle.json"}
```

## Prepare a SWE-bench bundle explicitly

The normal `collect:swebench-baselines` command prepares bundles for you. Use
`prepare:swebench-task` when you want to inspect a bundle, edit its prompt, or
feed it through the generic collector:

```bash
bun run prepare:swebench-task -- \
  --instance-id pallets__flask-5014 \
  --out-dir runs/prepared/pallets__flask-5014 \
  --force
```

The command fetches the row from `SWE-bench/SWE-bench_Verified`, checks out its
`base_commit`, writes the issue prompt, generates the official SWE-bench
verifier, and selects the official prebuilt per-instance image. Official
SWE-bench verifier scripts expect the sandbox workdir to be `/testbed`.

The generated bundle also contains `oracle-task.json` outside `repo/`. It is
adapter metadata and is not exposed to the agent. Pass `--no-oracle-task` to
omit it.

To prepare from a local benchmark row, pass `--task-json <path>`. To override
the container, pass `--runtime-image <image>`. Any setup required by that image
must be baked into it.

Collect the prepared bundle with the generic command:

```bash
bun run collect:sandbox-baselines -- \
  --task-bundle runs/prepared/pallets__flask-5014/task-bundle.json \
  --best-model fireworks/deepseek-v4-pro:high \
  --max-turns 50 \
  --out-dir runs/prepared-flask-collection
```

After the baseline completes, use `collect:sandbox-forks` against
`runs/prepared-flask-collection` as shown above.
