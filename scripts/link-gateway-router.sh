#!/usr/bin/env bash
# Point dari-gateway at the local dari-router checkout instead of the npm release.
# The gateway's manifest pins the published router so the public mirror installs
# unchanged; monorepo validation links the local router so gateway changes are
# tested against router source. Run after `bun install` in dari-gateway and
# after building dari-router.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
router="$root/dari-router"
target="$root/dari-gateway/node_modules/@mupt-ai/dari-router"

if [ ! -f "$router/dist/index.js" ]; then
  echo "Build dari-router first: (cd dari-router && bun install --frozen-lockfile && bun run build)" >&2
  exit 1
fi

mkdir -p "$(dirname "$target")"
rm -rf "$target"
ln -s "$router" "$target"
echo "Linked $target -> $router"
