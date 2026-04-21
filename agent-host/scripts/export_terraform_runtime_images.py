#!/usr/bin/env python3
"""Export current runtime image values from Terraform state JSON."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


RESOURCE_ENV_MAP = {
    "module.agent_host_stack.google_cloud_run_v2_service.api": "TF_VAR_cloud_run_image",
    "module.agent_host_stack.google_cloud_run_v2_worker_pool.worker": "TF_VAR_session_worker_pool_image",
    "module.agent_host_stack.google_cloud_run_v2_worker_pool.pi_worker": "TF_VAR_pi_kernel_worker_pool_image",
    "module.agent_host_stack.google_cloud_run_v2_job.db_migrate": "TF_VAR_db_migration_image",
}


def _iter_resources(module: dict[str, Any]) -> list[dict[str, Any]]:
    resources = list(module.get("resources", []))
    for child in module.get("child_modules", []):
        resources.extend(_iter_resources(child))
    return resources


def _find_first_image(value: Any) -> str | None:
    if isinstance(value, dict):
        image = value.get("image")
        if isinstance(image, str) and image:
            return image
        for nested in value.values():
            found = _find_first_image(nested)
            if found is not None:
                return found
        return None
    if isinstance(value, list):
        for nested in value:
            found = _find_first_image(nested)
            if found is not None:
                return found
    return None


def main() -> int:
    if len(sys.argv) != 2:
        print(
            "usage: export_terraform_runtime_images.py <terraform-show-json>",
            file=sys.stderr,
        )
        return 2

    show_path = Path(sys.argv[1])
    data = json.loads(show_path.read_text(encoding="utf-8"))
    root_module = data.get("values", {}).get("root_module")
    if not isinstance(root_module, dict):
        return 0

    resources = {
        resource["address"]: resource
        for resource in _iter_resources(root_module)
        if isinstance(resource, dict) and "address" in resource
    }

    for address, env_name in RESOURCE_ENV_MAP.items():
        resource = resources.get(address)
        if not isinstance(resource, dict):
            continue
        image = _find_first_image(resource.get("values"))
        if image:
            print(f"{env_name}={image}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
