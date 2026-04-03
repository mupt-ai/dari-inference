"""Command-line entrypoint for the Dari CLI."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence

from .deploy import deploy_checkout, prepare_deploy_request


def build_parser() -> argparse.ArgumentParser:
    """Build the root CLI parser."""
    parser = argparse.ArgumentParser(prog="dari")
    subparsers = parser.add_subparsers(dest="command", required=True)

    deploy_parser = subparsers.add_parser(
        "deploy",
        help="Package the current checkout and publish it to Dari.",
    )
    deploy_parser.add_argument(
        "repo_root",
        nargs="?",
        default=".",
        help="Path to the repo checkout to deploy.",
    )
    deploy_parser.add_argument(
        "--api-url",
        default=os.environ.get("DARI_API_URL", "https://api.dari.dev"),
        help="Base URL for the Dari control-plane API.",
    )
    deploy_parser.add_argument(
        "--api-key",
        default=os.environ.get("DARI_API_KEY"),
        help="Bearer token for the Dari API.",
    )
    deploy_parser.add_argument(
        "--agent-id",
        default=os.environ.get("DARI_AGENT_ID"),
        help="Existing agent ID to publish a new version for.",
    )
    deploy_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the prepared publish request instead of sending it.",
    )
    deploy_parser.set_defaults(handler=_handle_deploy)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    return args.handler(args)


def _handle_deploy(args: argparse.Namespace) -> int:
    prepared = prepare_deploy_request(
        args.repo_root,
        agent_id=args.agent_id,
        environ=os.environ,
    )

    if args.dry_run:
        print(
            json.dumps(
                {
                    "endpoint": prepared.endpoint,
                    "payload": prepared.payload,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    if not args.api_key:
        raise SystemExit("DARI_API_KEY is required unless --dry-run is set.")

    response = deploy_checkout(
        args.repo_root,
        api_url=args.api_url,
        api_key=args.api_key,
        agent_id=args.agent_id,
        environ=os.environ,
    )
    print(json.dumps(response, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
