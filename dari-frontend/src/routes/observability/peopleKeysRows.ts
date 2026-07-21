import type {
  RoutingActivityIdentity,
  RoutingActivityIdentityApiKey,
} from "@/lib/routingPeopleActivity";

export type IdentitySortColumn =
  | "identity"
  | "keys"
  | "conversations"
  | "messages"
  | "tokens"
  | "spend"
  | "lastActive";

export type IdentityScope = "all" | "people" | "keys";

export type IdentitySort = {
  column: IdentitySortColumn;
  direction: "asc" | "desc";
};

export type IdentityRow = {
  id: string;
  name: string;
  secondary: string;
  tertiary: string;
  personId: string | null;
  apiKeys: RoutingActivityIdentityApiKey[];
  conversations: number;
  messages: number;
  modelSteps: number;
  tokens: number;
  spend: number;
  lastActive: string;
  modelMix: RoutingActivityIdentity["model_mix"];
};

export const IDENTITY_SCOPE_OPTIONS: Array<{
  value: IdentityScope;
  label: string;
}> = [
  { value: "all", label: "All" },
  { value: "people", label: "People" },
  { value: "keys", label: "Keys" },
];

export const PEOPLE_KEYS_PAGE_SIZE = 20;

export const IDENTITY_SORT_DEFAULTS: Record<
  IdentitySortColumn,
  IdentitySort["direction"]
> = {
  identity: "asc",
  keys: "desc",
  conversations: "desc",
  messages: "desc",
  tokens: "desc",
  spend: "desc",
  lastActive: "desc",
};

export function buildIdentityRows(
  identities: RoutingActivityIdentity[],
): IdentityRow[] {
  return identities.map((identity) => {
    const personId =
      identity.identity_type === "person" ? identity.user_id : null;
    const secondary = personId
      ? (identity.email ?? "Unknown Email")
      : "Shared / Unassigned";
    const tertiary = personId
      ? identity.api_keys
          .map((key) => `${key.label} (${key.key_prefix}…)`)
          .join(", ") || "No API Key"
      : identity.api_keys[0]
        ? `${identity.api_keys[0].key_prefix}…`
        : "No API Key";

    return {
      id: identity.id,
      name: identity.name,
      secondary,
      tertiary,
      personId,
      apiKeys: identity.api_keys,
      conversations: identity.conversations,
      messages: identity.messages_sent,
      modelSteps: identity.model_steps,
      tokens: identity.provider_total_tokens,
      spend: Number(identity.provider_spend_usd ?? 0),
      lastActive: identity.latest_at,
      modelMix: identity.model_mix,
    };
  });
}

export function nextIdentitySort(
  current: IdentitySort,
  column: IdentitySortColumn,
): IdentitySort {
  if (current.column !== column) {
    return { column, direction: IDENTITY_SORT_DEFAULTS[column] };
  }
  return {
    column,
    direction: current.direction === "asc" ? "desc" : "asc",
  };
}
