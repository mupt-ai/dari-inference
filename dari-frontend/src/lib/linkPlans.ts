/** A plan or API key the user can share with an endpoint. */
export type LinkPlan = {
  id: string;
  // A subscription's kind, such as `openai_codex`, or `api_key`.
  kind: string;
  // What to call it: "ChatGPT", "OpenRouter".
  title: string;
  // For an API key: the provider it is a key for.
  provider?: string;
  // "ChatGPT Plus/Pro", or "OpenAI API Key".
  plan: string;
  label: string | null;
  account_email: string | null;
  // `any_app`, or a plan that serves only its own client, such as `claude_code_only`.
  serves: string;
};

// The client a plan that serves only one is limited to.
const ONLY_CLIENTS: Record<string, string> = {
  claude_code_only: "Claude Code",
  muse_code_only: "Muse Code",
};

/** What to call a plan or key: its account or label, else its kind. */
export function planName(plan: LinkPlan): string {
  return plan.label ?? plan.title;
}

/** Its plan, and the one client it serves when it serves only one. */
export function planDetail(plan: LinkPlan): string {
  const only = ONLY_CLIENTS[plan.serves];
  return only === undefined ? plan.plan : `${plan.plan} · ${only} Only`;
}
