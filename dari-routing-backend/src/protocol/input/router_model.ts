/* The router exposes one logical model, `dari/routing`. Anthropic-SDK clients
   (Claude Desktop / Cowork) only mark a discovered model "usable" when its id
   maps to a Claude family tier, so the Anthropic-facing surfaces also accept
   bare tier names as synonyms. The alias carries no routing meaning — the
   selector decides the executed model — it only keeps every tier a harness can
   emit (fable main threads, opus subagents, haiku background work) funneling
   into the router instead of leaking to a direct provider call. */

export const CANONICAL_ROUTER_MODEL = "dari/routing";

/* Full anthropicFamilyTier enum per Anthropic's third-party gateway docs,
   ordered most to least capable; discovery advertises them in this order. */
export const ROUTER_MODEL_TIERS = ["mythos", "opus", "fable", "sonnet", "haiku"] as const;

const ROUTER_MODELS = new Set<string>([CANONICAL_ROUTER_MODEL, ...ROUTER_MODEL_TIERS]);

export function isRouterModel(model: string): boolean {
  return ROUTER_MODELS.has(model);
}
