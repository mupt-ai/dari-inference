"""Wait for a tmux training run and resume failed runs from their newest checkpoint."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True, help="initial tmux session to wait for")
    parser.add_argument("--run-dir", required=True, help="directory containing train.exit, train.log, and adapter/")
    parser.add_argument("--max-restarts", type=int, default=2)
    parser.add_argument("--poll-seconds", type=int, default=30)
    parser.add_argument("command", nargs=argparse.REMAINDER, help="resume command after --; use {checkpoint} placeholder")
    args = parser.parse_args()
    if args.command[:1] == ["--"]:
        args.command = args.command[1:]
    if not args.command or "{checkpoint}" not in args.command:
        parser.error("resume command must follow -- and contain a {checkpoint} argument")
    return args


def session_running(name: str) -> bool:
    return subprocess.run(
        ["tmux", "has-session", "-t", f"={name}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    ).returncode == 0


def newest_checkpoint(adapter_dir: Path) -> Path | None:
    checkpoints: list[tuple[int, Path]] = []
    for path in adapter_dir.glob("checkpoint-*"):
        try:
            checkpoints.append((int(path.name.removeprefix("checkpoint-")), path))
        except ValueError:
            continue
    return max(checkpoints, default=(0, None), key=lambda item: item[0])[1]


def read_status(path: Path) -> int | None:
    if not path.exists():
        return None
    try:
        return int(path.read_text().strip())
    except ValueError:
        return None


def main() -> None:
    args = parse_args()
    run_dir = Path(args.run_dir)
    exit_path = run_dir / "train.exit"
    log_path = run_dir / "train.log"
    supervisor_log = run_dir / "watchdog.log"

    with supervisor_log.open("a", buffering=1) as status_log:
        status_log.write(f"waiting for initial session {args.session}\n")
        while session_running(args.session):
            time.sleep(args.poll_seconds)
        status = read_status(exit_path)
        status_log.write(f"initial session ended status={status}\n")
        if status == 0:
            return

        for restart in range(1, args.max_restarts + 1):
            checkpoint = newest_checkpoint(run_dir / "adapter")
            if checkpoint is None:
                status_log.write("cannot resume: no policy checkpoint exists\n")
                return
            command = [str(checkpoint) if item == "{checkpoint}" else item for item in args.command]
            exit_path.unlink(missing_ok=True)
            status_log.write(f"restart={restart} checkpoint={checkpoint}\n")
            with log_path.open("a") as train_log:
                train_log.write(f"\nwatchdog restart={restart} checkpoint={checkpoint}\n")
                status = subprocess.run(
                    command,
                    cwd=Path.cwd(),
                    env=os.environ.copy(),
                    stdout=train_log,
                    stderr=subprocess.STDOUT,
                    check=False,
                ).returncode
            exit_path.write_text(f"{status}\n")
            status_log.write(f"restart={restart} ended status={status}\n")
            if status == 0:
                return
        status_log.write(f"gave up after {args.max_restarts} restarts\n")
        sys.exit(status or 1)


if __name__ == "__main__":
    main()
