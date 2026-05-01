#!/usr/bin/env bash
set -eu

rpc_dir="$1"
in_path="$2"
out_path="$3"
err_path="$4"
pid_path="$5"
server_path="$6"

mkdir -p "$rpc_dir"
if [ -f "$pid_path" ]; then
  kill "$(cat "$pid_path")" 2>/dev/null || true
fi
rm -f "$in_path" "$out_path" "$err_path" "$pid_path"
mkfifo "$in_path"
: > "$out_path"
: > "$err_path"
nohup sh -c 'while true; do cat "$1"; done | node "$2" >> "$3" 2>> "$4"' sh "$in_path" "$server_path" "$out_path" "$err_path" >/dev/null 2>&1 &
echo $! > "$pid_path"
sleep 0.2
kill -0 "$(cat "$pid_path")" 2>/dev/null || (cat "$err_path" >&2; exit 1)
