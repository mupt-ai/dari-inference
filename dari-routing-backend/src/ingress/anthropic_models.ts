/* Anthropic-compatible model discovery. Claude Desktop, Cowork, and other
   Anthropic-SDK gateway clients list models before first use and parse the
   Anthropic list shape ({data: [{type: "model", ...}]}), not the Codex
   catalog shape. Fixed created_at keeps the response byte-stable. */

const ROUTER_MODEL_CREATED_AT = "2026-01-01T00:00:00Z";

export function anthropicModelsResponse(): Record<string, unknown> {
  return {
    data: [
      {
        type: "model",
        id: "dari/routing",
        display_name: "Dari Routing",
        created_at: ROUTER_MODEL_CREATED_AT,
      },
    ],
    first_id: "dari/routing",
    last_id: "dari/routing",
    has_more: false,
  };
}
