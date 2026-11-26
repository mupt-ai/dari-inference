import { expect, test } from "bun:test";

import type { LocalSubscription } from "../src/lib/auth";
import { groupLocalSubscriptions } from "../src/lib/localSubscriptions";

function copy(overrides: Partial<LocalSubscription>): LocalSubscription {
  return {
    id: "id",
    gateway_id: "gw",
    gateway_name: "Laptop",
    local_id: "local",
    provider: "anthropic_claude_code",
    label: null,
    account_id: null,
    account_email: null,
    plan: null,
    connected_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
    last_used_at: null,
    unavailable_until: null,
    unavailable_reason: null,
    model_holds: [],
    usage: null,
    ...overrides,
  };
}

test("one account on two computers is one row with a badge for each", () => {
  const accounts = groupLocalSubscriptions([
    copy({ id: "a", gateway_name: "Mac mini", account_email: "Me@Example.com" }),
    copy({
      id: "b",
      gateway_name: "Laptop",
      account_email: "me@example.com",
      last_used_at: "2026-11-20T00:00:00Z",
    }),
  ]);
  expect(accounts).toHaveLength(1);
  expect(accounts[0].computers).toEqual(["Laptop", "Mac mini"]);
  expect(accounts[0].shown.id).toBe("b");
});

test("different accounts stay separate rows", () => {
  const accounts = groupLocalSubscriptions([
    copy({ id: "a", account_email: "one@example.com" }),
    copy({ id: "b", gateway_name: "Mac mini", account_email: "two@example.com" }),
  ]);
  expect(accounts.map((account) => account.shown.id)).toEqual(["a", "b"]);
});

test("a copy with no account id or email stays alone", () => {
  const accounts = groupLocalSubscriptions([
    copy({ id: "a" }),
    copy({ id: "b", gateway_name: "Mac mini" }),
  ]);
  expect(accounts).toHaveLength(2);
});

test("a copy matching any copy of an account joins it, not only the first", () => {
  const accounts = groupLocalSubscriptions([
    copy({ id: "a", gateway_name: "Desk", account_email: "me@example.com" }),
    copy({ id: "b", gateway_name: "Laptop", account_id: "acct_1", account_email: "me@example.com" }),
    copy({ id: "c", gateway_name: "Mac mini", account_id: "acct_1" }),
  ]);
  expect(accounts).toHaveLength(1);
  expect(accounts[0]!.computers).toEqual(["Desk", "Laptop", "Mac mini"]);
});
