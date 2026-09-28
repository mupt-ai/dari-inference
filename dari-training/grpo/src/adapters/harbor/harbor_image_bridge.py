"""Build a Modal image for a Harbor environment: a registry image or a Dockerfile.

The TypeScript sandbox client can only consume images that already exist, so
this bridge hydrates the image through the Python SDK (a one-command sandbox
forces the build) and prints its id and working directory on a marker line.
Every image ends as root: setup, collection, and verification switch users
themselves. Build logs stream to stdout; the marker line is last.
"""

from __future__ import annotations

import argparse
import json

import modal


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-name", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--registry", help="image reference")
    source.add_argument("--context", help="directory holding a Dockerfile")
    parser.add_argument("--environment", default=None)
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
        sandbox = modal.Sandbox.create("pwd", app=app, image=image, timeout=300)
    sandbox.wait(raise_on_termination=False)
    exit_code = sandbox.returncode
    workdir = sandbox.stdout.read().strip()
    sandbox.terminate()
    if exit_code != 0 or not workdir.startswith("/"):
        raise SystemExit(f"could not read the image's working directory (exit {exit_code}): {workdir!r}")
    print(
        "HARBOR_IMAGE_JSON "
        + json.dumps(
            {
                "schemaVersion": 1,
                "kind": "harbor_modal_image",
                "imageId": image.object_id,
                "workdir": workdir,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
