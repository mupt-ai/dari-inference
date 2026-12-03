/** A plan or API key the user can share with an endpoint. */
export type LinkPlan = {
  id: string;
  // A subscription's kind, such as `vercel_token_pass`, or `api_key`.
  kind: string;
  // What to call it: "Vercel Token Pass", "OpenRouter".
  title: string;
  // For an API key: the provider it is a key for.
  provider?: string;
  // "Vercel Token Pass", or "OpenAI API Key".
  plan: string;
  label: string | null;
  account_email: string | null;
};

/** What to call a plan or key: its account or label, else its kind. */
export function planName(plan: LinkPlan): string {
  return plan.label ?? plan.title;
}
