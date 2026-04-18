"""Runner sources materialized into sandboxes for managed custom tools."""

from __future__ import annotations

PYTHON_CUSTOM_TOOL_RUNNER = """\
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import os
import sys
import traceback
import types
from pathlib import Path

CONFIG_ERROR_PREFIX = "DARI_CUSTOM_TOOL_CONFIG_ERROR:"


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{CONFIG_ERROR_PREFIX} missing required env var {name!r}.")
    return value


def load_module(module_path: str):
    spec = importlib.util.spec_from_file_location("dari_custom_tool_entry", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(
            f"{CONFIG_ERROR_PREFIX} tool handler file {module_path!r} could not be loaded."
        )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ensure_package_module(name: str, path: Path) -> None:
    existing = sys.modules.get(name)
    if existing is not None:
        return
    module = types.ModuleType(name)
    module.__package__ = name
    module.__path__ = [str(path)]
    sys.modules[name] = module


def load_module_in_bundle_package(module_path: str, bundle_root: str):
    handler_file = Path(module_path)
    bundle_root_path = Path(bundle_root)
    try:
        relative_parent = handler_file.parent.relative_to(bundle_root_path)
    except ValueError:
        return load_module(module_path)

    root_package = "dari_custom_tool_bundle"
    ensure_package_module(root_package, bundle_root_path)

    package_name = root_package
    current_dir = bundle_root_path
    for index, segment in enumerate(relative_parent.parts):
        current_dir = current_dir / segment
        package_name = f"{package_name}.p{index}"
        ensure_package_module(package_name, current_dir)

    module_name = f"{package_name}.entry"
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(
            f"{CONFIG_ERROR_PREFIX} tool handler file {module_path!r} could not be loaded."
        )
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


async def invoke_handler(handler, args):
    result = handler(args)
    if inspect.isawaitable(result):
        result = await result
    return result


def main() -> int:
    try:
        handler_path = require_env("DARI_TOOL_HANDLER_PATH")
        export_name = require_env("DARI_TOOL_HANDLER_EXPORT")
        output_path = require_env("DARI_TOOL_OUTPUT_PATH")
        bundle_root = os.environ.get("DARI_SOURCE_BUNDLE_ROOT", "").strip()

        handler_file = Path(handler_path)
        if not handler_file.is_file():
            raise RuntimeError(
                f"{CONFIG_ERROR_PREFIX} tool handler file {handler_path!r} was not found."
            )

        sys.path.insert(0, str(handler_file.parent))
        if bundle_root:
            sys.path.insert(0, bundle_root)

        module = (
            load_module_in_bundle_package(handler_path, bundle_root)
            if bundle_root
            else load_module(handler_path)
        )
        handler = getattr(module, export_name, None)
        if not callable(handler):
            raise RuntimeError(
                f"{CONFIG_ERROR_PREFIX} tool handler export {export_name!r} was not found or was not callable in {handler_path!r}."
            )

        raw_args = sys.stdin.read()
        args = None if not raw_args.strip() else json.loads(raw_args)
        result = asyncio.run(invoke_handler(handler, args))
        output_file = Path(output_path)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_text(json.dumps({"result": result}), encoding="utf-8")
        return 0
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
"""

TYPESCRIPT_CUSTOM_TOOL_RUNNER = """\
import { access, mkdir, writeFile } from "node:fs/promises";
import { dirname } from "node:path";
import { pathToFileURL } from "node:url";

const CONFIG_ERROR_PREFIX = "DARI_CUSTOM_TOOL_CONFIG_ERROR:";

function requireEnv(name) {
\tconst value = (process.env[name] ?? "").trim();
\tif (!value) {
\t\tthrow new Error(`${CONFIG_ERROR_PREFIX} missing required env var ${JSON.stringify(name)}.`);
\t}
\treturn value;
}

async function readStdin() {
\tconst chunks = [];
\tfor await (const chunk of process.stdin) {
\t\tchunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk)));
\t}
\treturn Buffer.concat(chunks).toString("utf-8");
}

async function main() {
\tconst handlerPath = requireEnv("DARI_TOOL_HANDLER_PATH");
\tconst exportName = requireEnv("DARI_TOOL_HANDLER_EXPORT");
\tconst outputPath = requireEnv("DARI_TOOL_OUTPUT_PATH");
\ttry {
\t\tawait access(handlerPath);
\t} catch {
\t\tthrow new Error(
\t\t\t`${CONFIG_ERROR_PREFIX} tool handler file ${JSON.stringify(handlerPath)} was not found.`,
\t\t);
\t}
\tconst module = await import(pathToFileURL(handlerPath).href);
\tconst handler = module[exportName];
\tif (typeof handler !== "function") {
\t\tthrow new Error(
\t\t\t`${CONFIG_ERROR_PREFIX} tool handler export ${JSON.stringify(exportName)} was not found or was not callable in ${JSON.stringify(handlerPath)}.`,
\t\t);
\t}
\tconst rawArgs = await readStdin();
\tconst args = rawArgs.trim() ? JSON.parse(rawArgs) : null;
\tconst result = await handler(args);
\tawait mkdir(dirname(outputPath), { recursive: true });
\tawait writeFile(outputPath, JSON.stringify({ result }), "utf-8");
}

main().catch((error) => {
\tconsole.error(error?.stack ?? String(error));
\tprocess.exitCode = 1;
});
"""
