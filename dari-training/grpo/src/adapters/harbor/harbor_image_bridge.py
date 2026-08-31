"""Build a Modal image from a Harbor task's environment Dockerfile.

The TypeScript sandbox client can only consume images that already exist, so
this bridge hydrates the image through the Python SDK (a one-command sandbox
forces the build) and prints its id on a marker line. Build logs stream to
stdout; the marker line is last.
"""

from __future__ import annotations

import argparse
import json

import modal


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-name", required=True)
    parser.add_argument("--dockerfile", required=True, help="path relative to --context")
    parser.add_argument("--context", required=True)
    parser.add_argument("--environment", default=None)
    args = parser.parse_args()

    lookup_kwargs = {"create_if_missing": True}
    if args.environment is not None:
        lookup_kwargs["environment_name"] = args.environment
    app = modal.App.lookup(args.app_name, **lookup_kwargs)
    image = modal.Image.from_dockerfile(
        f"{args.context.rstrip('/')}/{args.dockerfile}",
        context_dir=args.context,
    )
    with modal.enable_output():
        sandbox = modal.Sandbox.create("true", app=app, image=image, timeout=300)
    sandbox.wait(raise_on_termination=False)
    sandbox.terminate()
    print(
        "HARBOR_IMAGE_JSON "
        + json.dumps(
            {
                "schemaVersion": 1,
                "kind": "harbor_modal_image",
                "imageId": image.object_id,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
