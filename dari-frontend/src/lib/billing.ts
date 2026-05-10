import { apiFetch } from "@/lib/api";

export type CreditPurchaseConfig = {
  minimum_amount_usd: string;
  maximum_amount_usd: string;
  monthly_subscription_credit_usd: string;
};

type CheckoutSessionResponse = {
  checkout_session_id: string;
  checkout_url: string;
};

type CancelSubscriptionResponse = {
  subscription_id: string;
  status: string;
  cancel_at_period_end: boolean;
};

export async function getCreditPurchaseConfig(): Promise<CreditPurchaseConfig> {
  return apiFetch<CreditPurchaseConfig>("/v1/billing/credit-purchase-config");
}

export async function createCreditCheckoutSession(
  organizationId: string,
  amountUsd: string
): Promise<CheckoutSessionResponse> {
  return apiFetch<CheckoutSessionResponse>(
    `/v1/billing/organizations/${organizationId}/checkout-sessions`,
    {
      method: "POST",
      body: { amount_usd: amountUsd },
    }
  );
}

export async function createSubscriptionCheckoutSession(
  organizationId: string
): Promise<CheckoutSessionResponse> {
  return apiFetch<CheckoutSessionResponse>(
    `/v1/billing/organizations/${organizationId}/subscription-checkout-sessions`,
    { method: "POST" }
  );
}

export async function cancelSubscription(
  organizationId: string
): Promise<CancelSubscriptionResponse> {
  return apiFetch<CancelSubscriptionResponse>(
    `/v1/billing/organizations/${organizationId}/subscription/cancel`,
    { method: "POST" }
  );
}

export async function resumeSubscription(
  organizationId: string
): Promise<CancelSubscriptionResponse> {
  return apiFetch<CancelSubscriptionResponse>(
    `/v1/billing/organizations/${organizationId}/subscription/resume`,
    { method: "POST" }
  );
}
