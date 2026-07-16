#!/usr/bin/env python3
import json
import sys
from typing import Optional

from swebench.harness.constants import (
    APPLY_PATCH_FAIL,
    END_TEST_OUTPUT,
    FAIL_ONLY_REPOS,
    FAIL_TO_PASS,
    PASS_TO_PASS,
    RESET_FAILED,
    START_TEST_OUTPUT,
    TESTS_ERROR,
    TESTS_TIMEOUT,
    EvalType,
)
from swebench.harness.grading import get_eval_tests_report, get_resolution_status
from swebench.harness.log_parsers import MAP_REPO_TO_PARSER
from swebench.harness.test_spec.python import get_test_directives
from swebench.harness.test_spec.test_spec import make_test_spec


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "test-spec"
    payload = json.loads(sys.stdin.read())
    if mode == "test-spec":
        print(json.dumps(build_test_spec(payload)))
        return
    if mode == "eval-result":
        print(json.dumps(parse_eval_result(payload)))
        return
    raise SystemExit(f"unknown mode: {mode}")


def build_test_spec(instance: dict) -> dict:
    spec = make_test_spec(instance, namespace=None)
    return {
        "schemaVersion": 1,
        "kind": "official_swebench_test_spec",
        "instanceId": spec.instance_id,
        "repo": spec.repo,
        "version": spec.version,
        "evalScript": spec.eval_script,
        "evalScriptList": spec.eval_script_list,
        "testDirectives": get_test_directives(instance),
        "failToPass": spec.FAIL_TO_PASS,
        "passToPass": spec.PASS_TO_PASS,
    }


def parse_eval_result(payload: dict) -> dict:
    spec = make_test_spec(payload["row"], namespace=None)
    stdout = payload.get("stdout") or ""
    stderr = payload.get("stderr") or ""

    for content in (stdout + "\n" + stderr, stderr + "\n" + stdout):
        result = evaluate_log(spec, content)
        if result is not None:
            return result

    return {
        "schemaVersion": 1,
        "kind": "official_swebench_eval_result",
        "found": False,
        "resolved": False,
        "resolution": "missing_test_output_markers",
        "badCodes": [],
        "statusMapCount": 0,
    }


def evaluate_log(spec, content: str) -> Optional[dict]:
    bad_markers = [APPLY_PATCH_FAIL, RESET_FAILED, TESTS_ERROR, TESTS_TIMEOUT]
    bad_codes = [marker for marker in bad_markers if marker in content]
    if bad_codes:
        return {
            "schemaVersion": 1,
            "kind": "official_swebench_eval_result",
            "found": False,
            "resolved": False,
            "resolution": "bad_code",
            "badCodes": bad_codes,
            "statusMapCount": 0,
        }

    if START_TEST_OUTPUT not in content or END_TEST_OUTPUT not in content:
        return None

    test_content = content.split(START_TEST_OUTPUT, 1)[1].split(END_TEST_OUTPUT, 1)[0]
    parser = MAP_REPO_TO_PARSER[spec.repo]
    status_map = parser(test_content, spec)
    if not status_map:
        status_map = parser(content, spec)

    eval_type = EvalType.FAIL_ONLY if spec.repo in FAIL_ONLY_REPOS else EvalType.PASS_AND_FAIL
    report = get_eval_tests_report(
        status_map,
        {FAIL_TO_PASS: spec.FAIL_TO_PASS, PASS_TO_PASS: spec.PASS_TO_PASS},
        eval_type=eval_type,
    )
    resolution = get_resolution_status(report)
    return {
        "schemaVersion": 1,
        "kind": "official_swebench_eval_result",
        "found": True,
        "resolved": resolution == "RESOLVED_FULL",
        "resolution": resolution,
        "badCodes": [],
        "statusMapCount": len(status_map),
        "report": report,
    }


if __name__ == "__main__":
    main()
