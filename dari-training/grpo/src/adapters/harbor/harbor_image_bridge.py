"""Build a Modal image for a Harbor environment: a registry image or a Dockerfile.

The TypeScript sandbox client can only consume images that already exist, so
this bridge hydrates the image through the Python SDK (a short-lived sandbox
forces the build) and prints its id, working directory, and project context
files on a marker line. Every image ends as root: setup, collection, and
verification switch users themselves. Build logs stream to stdout; the marker
line is last.
"""

from __future__ import annotations

import argparse
import json

import modal


def run(sandbox: modal.Sandbox, workdir: str | None, *command: str) -> str:
    process = sandbox.exec(*command, workdir=workdir)
    process.wait()
    if process.returncode != 0:
        raise SystemExit(f"{command!r} failed in the image (exit {process.returncode}): {process.stderr.read()}")
    return process.stdout.read()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-name", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--registry", help="image reference")
    source.add_argument("--context", help="directory holding a Dockerfile")
    parser.add_argument("--environment", default=None)
    parser.add_argument("--workdir", default=None, help="the task's workdir over the image's WORKDIR")
    parser.add_argument(
        "--find-context-files", required=True, help="shell script printing pi's project context files"
    )
    args = parser.parse_args()

    lookup_kwargs = {"create_if_missing": True}
    if args.environment is not None:
        lookup_kwargs["environment_name"] = args.environment
    app = modal.App.lookup(args.app_name, **lookup_kwargs)
    if args.registry is not None:
        image = modal.Image.from_registry(args.registry)
    else:
        context = args.context.rstrip("/")
        image = modal.Image.from_dockerfile(f"{context}/Dockerfile", context_dir=context)
    image = image.dockerfile_commands(["USER root"])
    with modal.enable_output():
        sandbox = modal.Sandbox.create("sleep", "300", app=app, image=image, workdir=args.workdir, timeout=300)
    try:
        workdir = run(sandbox, args.workdir, "pwd").strip()
        if not workdir.startswith("/"):
            raise SystemExit(f"could not read the image's working directory: {workdir!r}")
        paths = run(sandbox, workdir, "sh", "-c", args.find_context_files).splitlines()
        context_files = [{"path": path, "content": run(sandbox, workdir, "cat", path)} for path in paths]
    finally:
        sandbox.terminate()
    print(
        "HARBOR_IMAGE_JSON "
        + json.dumps(
            {
                "schemaVersion": 2,
                "kind": "harbor_modal_image",
                "imageId": image.object_id,
                "workdir": workdir,
                "contextFiles": context_files,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
