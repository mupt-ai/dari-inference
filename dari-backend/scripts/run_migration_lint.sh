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
#   bash scripts/run_migration_lint.sh                # revisions new since MIGRATION_LINT_BASE (origin/main), plus untracked ones
#   bash scripts/run_migration_lint.sh <revision.py>  # specific revision files

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

readonly SQUAWK_VERSION="2.65.0"
readonly VERSIONS_DIR="libs/db/alembic/versions"
readonly BASE_REF="${MIGRATION_LINT_BASE:-origin/main}"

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
  # Explicit checks: `set -e` is suppressed inside the caller's `if`.
  if ! git rev-parse --verify --quiet "${BASE_REF}" >/dev/null; then
    git fetch --quiet --depth=1 origin "${BASE_REF#origin/}" || return 1
  fi
  # Tree-to-tree comparison: works on shallow clones with no merge base.
  git diff --name-only --diff-filter=A --relative "${BASE_REF}" HEAD -- "${VERSIONS_DIR}" || return 1
  git ls-files --others --exclude-standard -- "${VERSIONS_DIR}" || return 1
}

render_revision() {
  # Runs the revision's upgrade() against an offline migration context, so
  # only this revision's DDL is produced, whatever its parents.
  uv run --frozen python - "$1" <<'PY'
import importlib.util
import io
import sys

from alembic.migration import MigrationContext
from alembic.operations import Operations

path = sys.argv[1]
spec = importlib.util.spec_from_file_location("lint_revision", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
buffer = io.StringIO()
context = MigrationContext.configure(
    dialect_name="postgresql", opts={"as_sql": True, "output_buffer": buffer}
)
# Inside the transaction Alembic runs it in, so an autocommit block (for
# CREATE INDEX CONCURRENTLY) renders as the COMMIT and BEGIN around it.
with Operations.context(context), context.begin_transaction():
    module.upgrade()
sys.stdout.write(buffer.getvalue())
PY
}

rendered=""
trap 'rm -rf "${rendered}"' EXIT

main() {
  local squawk
  squawk="$(ensure_squawk)"
  local listing
  if ! listing="$(collect_revisions "$@")"; then
    echo "Could not determine which Alembic revisions are new; refusing to pass." >&2
    return 1
  fi
  local revisions=()
  while IFS= read -r line; do
    [[ -n "${line}" ]] && revisions+=("${line}")
  done < <(printf '%s\n' "${listing}" | sort -u)
  if ((${#revisions[@]} == 0)); then
    echo "No new Alembic revisions to lint."
    return 0
  fi

  local failures=0
  rendered="$(mktemp -d "${TMPDIR:-/tmp}/dari-migration-lint.XXXXXX")"
  for revision in "${revisions[@]}"; do
    local sql
    sql="${rendered}/$(basename "${revision%.py}").sql"
    echo "Rendering ${revision}"
    if ! render_revision "${revision}" > "${sql}"; then
      echo "Could not render ${revision} offline; refusing to pass." >&2
      failures=$((failures + 1))
      continue
    fi
    if [[ ! -s "${sql}" ]]; then
      echo "No DDL in ${revision}."
      continue
    fi
    # as_sql rendering terminates every op.execute with ";" and follows it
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
