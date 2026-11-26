import type { LocalSubscription } from "@/lib/auth";

// One account connected on one or more of the user's computers.
export type LocalAccount = {
  // The copy whose usage and holds the row shows: the most recently used,
  // else the first.
  shown: LocalSubscription;
  copies: LocalSubscription[];
  // Each computer holding the account, sorted by name.
  computers: string[];
};

// sameAccount is whether two copies are one account: the same provider and
// account id, or, when either has no id, the same email in any case. A copy
// with neither is only ever itself.
function sameAccount(left: LocalSubscription, right: LocalSubscription): boolean {
  if (left.provider !== right.provider) return false;
  if (left.account_id && right.account_id) {
    return left.account_id === right.account_id;
  }
  if (!left.account_email || !right.account_email) return false;
  return left.account_email.toLowerCase() === right.account_email.toLowerCase();
}

// groupLocalSubscriptions folds each computer's copy of an account into one
// entry, in the order the accounts first appear.
export function groupLocalSubscriptions(
  subscriptions: LocalSubscription[],
): LocalAccount[] {
  const accounts: LocalAccount[] = [];
  for (const subscription of subscriptions) {
    // A copy joins the account any of its copies matches: one copy may carry
    // only an email and another only an id.
    let account = accounts.find((candidate) =>
      candidate.copies.some((copy) => sameAccount(copy, subscription)),
    );
    if (!account) {
      account = { shown: subscription, copies: [], computers: [] };
      accounts.push(account);
    }
    account.copies.push(subscription);
    account.computers.push(subscription.gateway_name);
    if (usedLater(subscription, account.shown)) account.shown = subscription;
  }
  for (const account of accounts) {
    account.computers.sort((left, right) => left.localeCompare(right));
  }
  return accounts;
}

function usedLater(left: LocalSubscription, right: LocalSubscription): boolean {
  if (!left.last_used_at) return false;
  if (!right.last_used_at) return true;
  return Date.parse(left.last_used_at) > Date.parse(right.last_used_at);
}
