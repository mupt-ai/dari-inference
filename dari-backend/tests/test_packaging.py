from __future__ import annotations

import importlib
from pathlib import Path
import tomllib


def test_setuptools_package_list_covers_all_agent_host_subpackages() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    config = tomllib.loads((repo_root / "pyproject.toml").read_text())
    setuptools_config = config["tool"]["setuptools"]
    configured = set(setuptools_config["packages"])
    package_dirs = set(setuptools_config["package-dir"])

    discovered: set[str] = set()
    for init_file in (repo_root / "libs").glob("*/src/agent_host/**/__init__.py"):
        src_root = next(parent for parent in init_file.parents if parent.name == "src")
        relative = init_file.parent.relative_to(src_root)
        discovered.add(".".join(relative.parts))

    assert discovered - configured == set()
    assert package_dirs == configured
    for package_dir in setuptools_config["package-dir"].values():
        assert (repo_root / package_dir).is_dir()


def test_packaged_import_smoke_for_runtime_subpackages() -> None:
    for module_name in (
        "agent_host.execution.cost_tracking",
        "agent_host.execution.storage.object_integrity",
        "agent_host.execution.storage.upload_tokens",
        "agent_host.execution.llm",
        "agent_host.execution.llm.openrouter",
        "agent_host.execution.tools",
    ):
        importlib.import_module(module_name)
