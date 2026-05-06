# Example Bundles

Minimal managed deployment bundles live in this directory.

- `hello-pi`: Pi-flavored TypeScript bundle

Each example includes a repo-root `dari.yml`, a system prompt file referenced
from `instructions.system`, and a discovered custom tool under
`tools/repo_search/`. A repo-root `Dockerfile` is only needed when the manifest
sets `sandbox.dockerfile`.
