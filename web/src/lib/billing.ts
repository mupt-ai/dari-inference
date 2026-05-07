import { apiFetch } from "@/lib/api";

export type CreditPurchaseConfig = {
  minimum_amount_usd: string;
  maximum_amount_usd: string;
};

type CheckoutSessionResponse = {
  checkout_session_id: string;
  checkout_url: string;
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
