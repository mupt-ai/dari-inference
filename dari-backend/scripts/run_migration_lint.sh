#!/usr/bin/env bash
# Lint the SQL that new Alembic revisions render, with Squawk.
#
# A migration runs while the previous API revision is still serving, so it
# has to be safe for the code before it and the code after it. Squawk sees
# only the DDL and refuses operations that can break a running client:
# dropping or renaming a column, adding a NOT NULL column without a default,
# changing a column type, and so on. A finding is a sequencing question, not
# a comment to add: make the migration additive, or split the change into
# releases and put `op.execute("-- squawk-ignore <rule>")` only in the
# contract migration that lands after the code stopped depending on the old
# shape. See AGENTS.md.
#
# Usage:
#   bash scripts/run_migration_lint.sh                # revisions new since MIGRATION_LINT_BASE (origin/main)
#   bash scripts/run_migration_lint.sh <revision.py>  # specific revision files

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

readonly SQUAWK_VERSION="2.65.0"
readonly VERSIONS_DIR="libs/db/alembic/versions"
readonly BASE_REF="${MIGRATION_LINT_BASE:-origin/main}"
# Offline rendering never connects, but the Alembic env still resolves a URL.
export DATABASE_URL="${DATABASE_URL:-postgresql://lint:lint@localhost:5432/lint}"

ensure_squawk() {
  if command -v squawk >/dev/null 2>&1 && [[ "$(squawk --version 2>/dev/null)" == "squawk ${SQUAWK_VERSION}" ]]; then
    command -v squawk
    return
  fi
  local cache="${XDG_CACHE_HOME:-${HOME}/.cache}/dari/squawk-${SQUAWK_VERSION}"
  local binary="${cache}/squawk"
  if [[ ! -x "${binary}" ]]; then
    local os arch asset
    case "$(uname -s)" in
      Darwin) os="darwin" ;;
      Linux) os="linux" ;;
      *) echo "Unsupported OS for Squawk: $(uname -s)" >&2; exit 1 ;;
    esac
    case "$(uname -m)" in
      arm64 | aarch64) arch="arm64" ;;
      x86_64 | amd64) arch="x64" ;;
      *) echo "Unsupported architecture for Squawk: $(uname -m)" >&2; exit 1 ;;
    esac
    asset="squawk-${os}-${arch}"
    mkdir -p "${cache}"
    echo "Downloading Squawk ${SQUAWK_VERSION} (${asset})" >&2
    curl -fsSL -o "${binary}" \
      "https://github.com/sbdchd/squawk/releases/download/v${SQUAWK_VERSION}/${asset}"
    chmod +x "${binary}"
  fi
  echo "${binary}"
}

collect_revisions() {
  if (($# > 0)); then
    printf '%s\n' "$@"
    return
  fi
  if ! git rev-parse --verify --quiet "${BASE_REF}" >/dev/null; then
    git fetch --quiet --depth=1 origin "${BASE_REF#origin/}"
  fi
  # Tree-to-tree comparison: works on shallow clones with no merge base.
  git diff --name-only --diff-filter=A --relative "${BASE_REF}" HEAD -- "${VERSIONS_DIR}"
  git ls-files --others --exclude-standard -- "${VERSIONS_DIR}"
}

revision_range() {
  uv run --frozen python - "$1" <<'PY'
import re
import sys

source = open(sys.argv[1], encoding="utf-8").read()
revision = re.search(r'^revision\s*=\s*["\']([^"\']+)["\']', source, re.M)
down = re.search(r"^down_revision\s*=\s*(.+)$", source, re.M)
if revision is None or down is None:
    sys.exit(f"{sys.argv[1]}: could not read revision identifiers")
target = down.group(1).strip()
if target.startswith("("):
    print("merge")  # merge revisions carry no DDL
elif target == "None":
    print(f"base:{revision.group(1)}")
else:
    print(f"{target.strip(chr(34) + chr(39))}:{revision.group(1)}")
PY
}

rendered=""
trap 'rm -rf "${rendered}"' EXIT

main() {
  local squawk
  squawk="$(ensure_squawk)"
  local revisions=()
  while IFS= read -r line; do
    [[ -n "${line}" ]] && revisions+=("${line}")
  done < <(collect_revisions "$@" | sort -u)
  if ((${#revisions[@]} == 0)); then
    echo "No new Alembic revisions to lint."
    return 0
  fi

  local failures=0
  rendered="$(mktemp -d "${TMPDIR:-/tmp}/dari-migration-lint.XXXXXX")"
  for revision in "${revisions[@]}"; do
    local range sql
    range="$(revision_range "${revision}")"
    if [[ "${range}" == "merge" ]]; then
      echo "Skipping merge revision ${revision}"
      continue
    fi
    sql="${rendered}/$(basename "${revision%.py}").sql"
    echo "Rendering ${revision} (${range})"
    uv run --frozen alembic -c libs/db/alembic.ini upgrade "${range}" --sql > "${sql}" 2>/dev/null
    # Offline rendering terminates every op.execute with ";" and follows it
    # with a blank line. Squawk needs "-- squawk-ignore <rule>" without the
    # semicolon and directly above the statement it covers.
    perl -0pi -e 's/^(--[ \t]*squawk-ignore[^;\n]*);[ \t]*\n(?:[ \t]*\n)*/$1\n/mg' "${sql}"
    if ! "${squawk}" -c .squawk.toml "${sql}"; then
      failures=$((failures + 1))
    fi
  done

  if ((failures > 0)); then
    cat >&2 <<'MSG'

Squawk found operations that can break the API revision still serving while
the migration runs. Make the change additive, or split it into releases and
mark only the contract migration with op.execute("-- squawk-ignore <rule>")
naming the release that stopped depending on the old shape. See AGENTS.md.
MSG
    return 1
  fi
  echo "Migration lint passed for ${#revisions[@]} revision(s)."
}

main "$@"
