import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { Plus, X } from "lucide-react";
import * as DialogPrimitive from "@radix-ui/react-dialog";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  cancelSubscription,
  createCreditCheckoutSession,
  createSubscriptionCheckoutSession,
  getCreditPurchaseConfig,
  resumeSubscription,
  type CreditPurchaseConfig,
} from "@/lib/billing";
import { getOrganizationUsage, type OrganizationUsage } from "@/lib/usage";
import { cn, formatUsd } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

const ENTERPRISE_BOOK_CALL_URL = "https://calendly.com/avyay-dari/30min";
const FREE_CONCURRENT_RUN_LIMIT = 3;
const PRO_CONCURRENT_RUN_LIMIT = 20;

export default function Usage() {
  const ctx = useOutletContext<AppContext>();
  const [usage, setUsage] = useState<OrganizationUsage | null>(null);
  const [purchaseConfig, setPurchaseConfig] = useState<CreditPurchaseConfig | null>(null);
  const [creditAmount, setCreditAmount] = useState("25.00");
  const [buyOpen, setBuyOpen] = useState(false);
  const [creditWarningOpen, setCreditWarningOpen] = useState(false);
  const [creditWarningDismissed, setCreditWarningDismissed] = useState(false);
  const [checkingOut, setCheckingOut] = useState(false);
  const [subscribing, setSubscribing] = useState(false);
  const [cancelingSubscription, setCancelingSubscription] = useState(false);
  const [resumingSubscription, setResumingSubscription] = useState(false);
  const [checkoutError, setCheckoutError] = useState<string | null>(null);
  const [subscriptionError, setSubscriptionError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setUsage(null);
    setError(null);
    setCreditWarningOpen(false);
    setCreditWarningDismissed(false);
    Promise.all([getOrganizationUsage(ctx.currentOrg.id), getCreditPurchaseConfig()])
      .then(([u, config]) => {
        if (!cancelled) {
          setUsage(u);
          setPurchaseConfig(config);
          setCreditAmount(config.minimum_amount_usd);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  const granted = usage ? moneyValue(usage.credit_granted_usd) : 0;
  const spent = usage ? moneyValue(usage.credit_used_usd) : 0;
  const remaining = usage ? moneyValue(usage.credit_remaining_usd) : 0;
  const llmSpent = usage ? moneyValue(usage.llm.total_cost_usd) : 0;
  const sandboxSpent = usage ? moneyValue(usage.sandbox.total_cost_usd) : 0;
  const usedPct =
    granted > 0 ? Math.min(100, Math.max(0, (spent / granted) * 100)) : 0;
  const exhausted = usage?.credit_exhausted ?? false;
  const requestedAmount = moneyValue(creditAmount);
  const minimumAmount = moneyValue(purchaseConfig?.minimum_amount_usd);
  const maximumAmount = moneyValue(purchaseConfig?.maximum_amount_usd);
  const monthlySubscriptionAmount = moneyValue(
    purchaseConfig?.monthly_subscription_credit_usd
  );
  const billingPlan = usage?.billing_plan ?? "free";
  const isPro = billingPlan === "pro";
  const subscriptionCanceling =
    usage?.billing_subscription_cancel_at_period_end ?? false;
  const subscriptionPeriodEnd = usage?.billing_subscription_current_period_end;
  const amountInvalid =
    !purchaseConfig ||
    requestedAmount < minimumAmount ||
    requestedAmount > maximumAmount ||
    !/^\d+(\.\d{1,2})?$/.test(creditAmount.trim());

  useEffect(() => {
    if (!usage?.credit_exhausted || creditWarningDismissed) return;
    setCreditWarningOpen(true);
  }, [creditWarningDismissed, usage?.credit_exhausted]);

  const openCreditPurchase = () => {
    setCreditWarningOpen(false);
    setCreditWarningDismissed(true);
    setCheckoutError(null);
    setBuyOpen(true);
  };

  const handleCreditWarningOpenChange = (open: boolean) => {
    setCreditWarningOpen(open);
    if (!open) setCreditWarningDismissed(true);
  };

  const startSubscriptionCheckout = async () => {
    setSubscribing(true);
    setSubscriptionError(null);
    try {
      const checkout = await createSubscriptionCheckoutSession(ctx.currentOrg.id);
      window.location.assign(checkout.checkout_url);
    } catch (e) {
      setSubscriptionError(e instanceof Error ? e.message : String(e));
      setSubscribing(false);
    }
  };

  const cancelProPlan = async () => {
    setCancelingSubscription(true);
    setSubscriptionError(null);
    try {
      await cancelSubscription(ctx.currentOrg.id);
      const refreshed = await getOrganizationUsage(ctx.currentOrg.id);
      setUsage(refreshed);
    } catch (e) {
      setSubscriptionError(e instanceof Error ? e.message : String(e));
    } finally {
      setCancelingSubscription(false);
    }
  };

  const resumeProPlan = async () => {
    setResumingSubscription(true);
    setSubscriptionError(null);
    try {
      await resumeSubscription(ctx.currentOrg.id);
      const refreshed = await getOrganizationUsage(ctx.currentOrg.id);
      setUsage(refreshed);
    } catch (e) {
      setSubscriptionError(e instanceof Error ? e.message : String(e));
    } finally {
      setResumingSubscription(false);
    }
  };

  const proAction = subscriptionCanceling ? resumeProPlan : cancelProPlan;
  const proActionLabel = subscriptionCanceling
    ? resumingSubscription
      ? "Resuming..."
      : "Resume Plan"
    : cancelingSubscription
      ? "Canceling..."
      : "Cancel Plan";

  const startCheckout = async () => {
    if (amountInvalid) {
      setCheckoutError(
        `Enter an amount between ${formatUsd(minimumAmount)} and ${formatUsd(maximumAmount)}.`
      );
      return;
    }
    setCheckingOut(true);
    setCheckoutError(null);
    try {
      const checkout = await createCreditCheckoutSession(
        ctx.currentOrg.id,
        Number(creditAmount).toFixed(2)
      );
      window.location.assign(checkout.checkout_url);
    } catch (e) {
      setCheckoutError(e instanceof Error ? e.message : String(e));
      setCheckingOut(false);
    }
  };

  return (
    <div className="px-6 py-6">
      <div className="mb-6">
        <h1 className="text-xl font-medium">Usage</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Spend and remaining credit for {ctx.currentOrg.name}.
        </p>
      </div>

      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {usage === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : usage ? (
        <div className="flex flex-col gap-6">
          <Card className={exhausted ? "border-destructive/50" : ""}>
            <CardHeader className="flex flex-row items-center justify-between gap-4 space-y-0">
              <CardTitle>Credit Balance</CardTitle>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={!purchaseConfig}
                onClick={() => {
                  setCheckoutError(null);
                  setBuyOpen(true);
                }}
                className="shrink-0 bg-white text-black hover:bg-white/90"
              >
                <Plus className="mr-1 h-4 w-4" />
                Buy Credits
              </Button>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div>
                <div className="text-3xl font-medium tracking-tight">
                  {formatUsd(remaining)}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  remaining of {formatUsd(granted)} granted
                </div>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className={exhausted ? "h-full bg-destructive" : "h-full bg-brand"}
                  style={{ width: `${usedPct}%` }}
                />
              </div>
              <div className="text-xs text-muted-foreground">
                {formatUsd(spent)} spent ({usedPct.toFixed(1)}%)
                {usage.next_credit_expiration_at
                  ? ` · expires ${formatDate(usage.next_credit_expiration_at)}`
                  : ""}
              </div>
              {exhausted && (
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  className="self-start"
                  onClick={() => {
                    setCreditWarningDismissed(false);
                    setCreditWarningOpen(true);
                  }}
                >
                  Add credits to resume messages
                </Button>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Plans</CardTitle>
              <CardDescription>Choose a plan.</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="grid gap-4 lg:grid-cols-3">
                <div
                  className={`flex min-h-72 flex-col border p-4 ${
                    isPro ? "border-border" : "border-primary bg-primary/5 shadow-sm"
                  }`}
                >
                  <div className="text-sm font-medium">Free</div>
                  <div className="mt-3 flex items-baseline gap-1">
                    <span className="text-3xl font-medium">$0</span>
                    <span className="text-sm text-muted-foreground">/mo</span>
                  </div>
                  <p className="mt-3 text-sm text-muted-foreground">
                    Trial credits and top-ups.
                  </p>
                  <ul className="mt-4 flex flex-1 flex-col gap-2 text-xs text-muted-foreground">
                    <li>• Trial credits</li>
                    <li>• One-off top-ups</li>
                    <li>• {formatCount(FREE_CONCURRENT_RUN_LIMIT, "concurrent run")}</li>
                    <li>• Usage metering</li>
                  </ul>
                  <Button type="button" variant="outline" disabled={isPro}>
                    {isPro ? "Available" : "Current Plan"}
                  </Button>
                </div>

                <div
                  className={`flex min-h-72 flex-col border p-4 ${
                    isPro ? "border-primary bg-primary/5 shadow-sm" : "border-border"
                  }`}
                >
                  <div className="text-sm font-medium">Pro</div>
                  <div className="mt-3 flex items-baseline gap-1">
                    <span className="text-3xl font-medium">
                      {formatUsd(monthlySubscriptionAmount)}
                    </span>
                    <span className="text-sm text-muted-foreground">/mo</span>
                  </div>
                  <p className="mt-3 text-sm text-muted-foreground">
                    {formatUsd(monthlySubscriptionAmount)} in credits monthly.
                  </p>
                  <ul className="mt-4 flex flex-1 flex-col gap-2 text-xs text-muted-foreground">
                    <li>• Monthly credits</li>
                    <li>• {formatCount(PRO_CONCURRENT_RUN_LIMIT, "concurrent run")}</li>
                    <li>• Auto-renews</li>
                    <li>• Usage controls</li>
                  </ul>
                  <div className="mt-4 flex flex-col gap-3">
                    {subscriptionError && (
                      <div className="border border-destructive/50 bg-destructive/10 p-2 text-xs text-destructive-foreground">
                        {subscriptionError}
                      </div>
                    )}
                    {isPro && subscriptionCanceling && (
                      <div className="border border-border bg-muted/40 p-2 text-xs text-muted-foreground">
                        Cancellation scheduled
                        {subscriptionPeriodEnd
                          ? ` for ${formatDate(subscriptionPeriodEnd)}.`
                          : "."}
                      </div>
                    )}
                    <Button
                      type="button"
                      variant={isPro && !subscriptionCanceling ? "destructive" : "default"}
                      disabled={
                        isPro
                          ? cancelingSubscription || resumingSubscription
                          : !purchaseConfig || subscribing
                      }
                      onClick={isPro ? proAction : startSubscriptionCheckout}
                    >
                      {isPro ? proActionLabel : subscribing ? "Starting..." : "Start Pro"}
                    </Button>
                  </div>
                </div>

                <div className="flex min-h-72 flex-col border border-border p-4">
                  <div className="text-sm font-medium">Enterprise</div>
                  <div className="mt-3 text-3xl font-medium">Custom</div>
                  <p className="mt-3 text-sm text-muted-foreground">
                    Custom limits and support.
                  </p>
                  <ul className="mt-4 flex flex-1 flex-col gap-2 text-xs text-muted-foreground">
                    <li>• Custom credits</li>
                    <li>• Custom concurrency</li>
                    <li>• Team support</li>
                    <li>• Procurement</li>
                  </ul>
                  <Button type="button" variant="outline" asChild>
                    <a href={ENTERPRISE_BOOK_CALL_URL}>Book a Call</a>
                  </Button>
                </div>
              </div>
            </CardContent>
          </Card>

          <CreditExhaustedDialog
            open={creditWarningOpen}
            onOpenChange={handleCreditWarningOpenChange}
            organizationName={ctx.currentOrg.name}
            remaining={remaining}
            onBuyCredits={openCreditPurchase}
            onStartPro={startSubscriptionCheckout}
            canStartPro={!isPro && Boolean(purchaseConfig)}
            startingPro={subscribing}
          />

          <BuyCreditsDialog
            open={buyOpen}
            onOpenChange={setBuyOpen}
            organizationName={ctx.currentOrg.name}
            purchaseConfig={purchaseConfig}
            creditAmount={creditAmount}
            onCreditAmountChange={setCreditAmount}
            minimumAmount={minimumAmount}
            maximumAmount={maximumAmount}
            checkingOut={checkingOut}
            checkoutError={checkoutError}
            onCheckout={startCheckout}
          />

          <Card>
            <CardHeader>
              <CardTitle>Breakdown</CardTitle>
              <CardDescription>Spend grouped by source.</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-2 text-xs text-muted-foreground">
              <div className="flex justify-between">
                <span className="uppercase tracking-widest">LLM</span>
                <span className="text-foreground">{formatUsd(llmSpent, 4)}</span>
              </div>
              <div className="flex justify-between">
                <span className="uppercase tracking-widest">Sandbox</span>
                <span className="text-foreground">
                  {formatUsd(sandboxSpent, 4)}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="uppercase tracking-widest">Events</span>
                <span className="text-foreground">
                  {usage.event_count.toLocaleString()}
                </span>
              </div>
            </CardContent>
          </Card>
        </div>
      ) : null}
    </div>
  );
}

function CreditExhaustedDialog({
  open,
  onOpenChange,
  organizationName,
  remaining,
  onBuyCredits,
  onStartPro,
  canStartPro,
  startingPro,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  organizationName: string;
  remaining: number;
  onBuyCredits: () => void;
  onStartPro: () => void;
  canStartPro: boolean;
  startingPro: boolean;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay
          className={cn(
            "fixed inset-0 z-50 bg-black/70 backdrop-blur-sm",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0"
          )}
        />
        <DialogPrimitive.Content
          className={cn(
            "fixed left-1/2 top-1/2 z-50 w-full max-w-md -translate-x-1/2 -translate-y-1/2",
            "border border-destructive/50 bg-card p-6 shadow-lg focus:outline-none",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0",
            "data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95"
          )}
        >
          <div className="flex items-start justify-between gap-4">
            <div>
              <DialogPrimitive.Title className="text-base font-medium text-foreground">
                You're out of credits
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="mt-2 text-sm leading-6 text-muted-foreground">
                {organizationName} has {formatUsd(remaining)} remaining. Add credits
                before sending another message.
              </DialogPrimitive.Description>
            </div>
            <button
              type="button"
              aria-label="Close"
              onClick={() => onOpenChange(false)}
              className="-mr-2 -mt-2 inline-flex h-8 w-8 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="mt-5 border border-destructive/50 bg-destructive/10 p-3 text-sm text-destructive-foreground">
            New agent messages will be rejected until this organization has an
            active credit balance.
          </div>

          <div className="mt-6 flex flex-col gap-2 sm:flex-row sm:justify-end">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onOpenChange(false)}
            >
              Not now
            </Button>
            {canStartPro && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={startingPro}
                onClick={onStartPro}
              >
                {startingPro ? "Starting Pro…" : "Start Pro"}
              </Button>
            )}
            <Button type="button" size="sm" onClick={onBuyCredits}>
              Buy Credits
            </Button>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function BuyCreditsDialog({
  open,
  onOpenChange,
  organizationName,
  purchaseConfig,
  creditAmount,
  onCreditAmountChange,
  minimumAmount,
  maximumAmount,
  checkingOut,
  checkoutError,
  onCheckout,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  organizationName: string;
  purchaseConfig: CreditPurchaseConfig | null;
  creditAmount: string;
  onCreditAmountChange: (value: string) => void;
  minimumAmount: number;
  maximumAmount: number;
  checkingOut: boolean;
  checkoutError: string | null;
  onCheckout: () => void;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay
          className={cn(
            "fixed inset-0 z-50 bg-black/70 backdrop-blur-sm",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0"
          )}
        />
        <DialogPrimitive.Content
          className={cn(
            "fixed left-1/2 top-1/2 z-50 w-full max-w-md -translate-x-1/2 -translate-y-1/2",
            "border border-border bg-card p-6 shadow-lg focus:outline-none",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0",
            "data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95"
          )}
        >
          <div className="flex items-start justify-between gap-4">
            <div>
              <DialogPrimitive.Title className="text-base font-medium text-foreground">
                Buy Dari Credits
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="mt-2 text-sm leading-6 text-muted-foreground">
                Credits are added to {organizationName} after Stripe confirms
                payment.
              </DialogPrimitive.Description>
            </div>
            <button
              type="button"
              aria-label="Close"
              onClick={() => onOpenChange(false)}
              disabled={checkingOut}
              className="-mr-2 -mt-2 inline-flex h-8 w-8 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground disabled:pointer-events-none disabled:opacity-50"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="mt-5 space-y-4">
            {purchaseConfig ? (
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-3">
                  <label htmlFor="credit-amount" className="text-sm font-medium">
                    Credits to buy
                  </label>
                  <span className="text-xs text-muted-foreground">
                    {formatUsd(minimumAmount)}–{formatUsd(maximumAmount)}
                  </span>
                </div>
                <Input
                  id="credit-amount"
                  type="number"
                  min={purchaseConfig.minimum_amount_usd}
                  max={purchaseConfig.maximum_amount_usd}
                  step="0.01"
                  value={creditAmount}
                  onChange={(event) => onCreditAmountChange(event.target.value)}
                  disabled={checkingOut}
                />
                <p className="text-xs leading-5 text-muted-foreground">
                  Choose an amount in USD. Checkout is handled securely by
                  Stripe.
                </p>
              </div>
            ) : (
              <div className="border border-border bg-muted/40 p-3 text-sm text-muted-foreground">
                Credit purchases are not currently configured.
              </div>
            )}

            {checkoutError && (
              <div className="border border-destructive/50 bg-destructive/10 p-3 text-xs text-destructive-foreground">
                {checkoutError}
              </div>
            )}
          </div>

          <div className="mt-6 flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={checkingOut}
              onClick={() => onOpenChange(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={checkingOut || !purchaseConfig}
              onClick={onCheckout}
            >
              {checkingOut ? "Checkout…" : "Checkout"}
            </Button>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function moneyValue(value: string | number | null | undefined): number {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) ? parsed : 0;
}

function formatDate(value: string): string {
  return new Date(value).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

function formatCount(value: number, label: string): string {
  return `${value.toLocaleString()} ${label}${value === 1 ? "" : "s"}`;
}
