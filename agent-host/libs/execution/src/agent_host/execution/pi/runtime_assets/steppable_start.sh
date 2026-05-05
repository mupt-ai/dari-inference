#!/usr/bin/env bash
set -eu

rpc_dir="$1"
pid_path="$2"
http_server_path="$3"
stdio_server_path="$4"
port="$5"

mkdir -p "$rpc_dir"
if [ -f "$pid_path" ]; then
  kill "$(cat "$pid_path")" 2>/dev/null || true
fi
rm -f "$pid_path"
nohup node "$http_server_path" "$port" "$stdio_server_path" >/dev/null 2>&1 &
echo $! > "$pid_path"
sleep 0.2
kill -0 "$(cat "$pid_path")" 2>/dev/null || exit 1
