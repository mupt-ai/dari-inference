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
attempt=0
while [ "$attempt" -lt 300 ]; do
  kill -0 "$(cat "$pid_path")" 2>/dev/null || exit 1
  if node -e '
const http = require("node:http");
const port = Number(process.argv[1]);
const req = http.get(
  { hostname: "127.0.0.1", port, path: "/health", timeout: 500 },
  (res) => {
    res.resume();
    process.exit(res.statusCode === 200 ? 0 : 1);
  },
);
req.on("timeout", () => {
  req.destroy();
  process.exit(1);
});
req.on("error", () => process.exit(1));
' "$port"; then
    exit 0
  fi
  attempt=$((attempt + 1))
  sleep 0.1
done
echo "Pi steppable HTTP RPC did not become healthy on port $port" >&2
exit 1
