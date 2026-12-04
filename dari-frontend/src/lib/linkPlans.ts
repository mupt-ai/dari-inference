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
  // For a plan kept on one of the user's computers: which, and whether it is
  // online. The plan serves only while it is.
  device?: { id: string; name: string; online: boolean };
  // Set while the plan is held at its usage limit.
  unavailable_until: string | null;
  // Quota windows the plan last reported, shortest first; empty when unknown.
  usage: LinkPlanWindow[];
};

export type LinkPlanWindow = {
  model_family?: "fable";
  window_minutes: number;
  // Share used, 0 to 1.
  utilization: number;
  resets_at: string;
};

/** What to call a quota window: "5 Hour", "Weekly", "Claude Fable Weekly". */
export function windowLabel(window: LinkPlanWindow): string {
  const minutes = window.window_minutes;
  const length =
    minutes === 10080
      ? "Weekly"
      : minutes === 43200
        ? "Monthly"
        : minutes % 1440 === 0
        ? `${minutes / 1440} Day`
        : minutes % 60 === 0
          ? `${minutes / 60} Hour`
          : `${minutes} Minute`;
  return window.model_family === "fable" ? `Claude Fable ${length}` : length;
}

/** What to call a plan or key: its account or label, else its kind. */
export function planName(plan: LinkPlan): string {
  return plan.label ?? plan.title;
}

export type LinkDevice = NonNullable<LinkPlan["device"]>;

/** One account's plan, on every computer that holds it. */
export type AccountPlan = {
  id: string;
  kind: string;
  name: string;
  devices: LinkDevice[];
  unavailable_until: string | null;
  usage: LinkPlanWindow[];
};

/**
 * The plans as accounts: one account signed in on several computers is one
 * plan with one quota, so its copies merge, keeping each window's highest
 * reading and the latest hold.
 */
export function accountPlans(plans: LinkPlan[]): AccountPlan[] {
  const accounts = new Map<string, AccountPlan>();
  for (const plan of plans) {
    const key = `${plan.kind} ${plan.account_email ?? plan.id}`;
    const account = accounts.get(key) ?? {
      id: plan.id,
      kind: plan.kind,
      name: planName(plan),
      devices: [],
      unavailable_until: null,
      usage: [],
    };
    if (plan.device) account.devices.push(plan.device);
    if ((plan.unavailable_until ?? "") > (account.unavailable_until ?? "")) {
      account.unavailable_until = plan.unavailable_until;
    }
    for (const window of plan.usage) {
      const at = account.usage.findIndex(
        (known) => windowLabel(known) === windowLabel(window),
      );
      if (at < 0) account.usage.push(window);
      else if (window.utilization > account.usage[at].utilization) {
        account.usage[at] = window;
      }
    }
    accounts.set(key, account);
  }
  return [...accounts.values()];
}
