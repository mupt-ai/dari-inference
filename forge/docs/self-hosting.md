# Self-hosting

Forge runners separate agent authoring from execution location.

A self-hosted backend should expose HTTP endpoints compatible with the runner protocol for sessions:

- `POST /agents/:agentId/sessions/:sessionId/prompt`
- `POST /agents/:agentId/sessions/:sessionId/step`
- `POST /agents/:agentId/sessions/:sessionId/advance`
- `POST /agents/:agentId/sessions/:sessionId/shell`
- `DELETE /agents/:agentId/sessions/:sessionId`

Self-hosted infrastructure is responsible for model credentials, sandbox execution, retries, logging, and durability.
