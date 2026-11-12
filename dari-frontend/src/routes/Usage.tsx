import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { Plus, X } from "lucide-react";
import * as DialogPrimitive from "@radix-ui/react-dialog";

import { HelpTooltip } from "@/components/EvalFormSections";
import {
  Card,
  CardContent,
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
import { cn, errorMessage, formatDate, formatUsd } from "@/lib/utils";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import type { AppContext } from "@/routes/AppLayout";

const ENTERPRISE_BOOK_CALL_URL = "https://calendly.com/avyay-dari/30min";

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
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  const granted = usage ? moneyValue(usage.credit_granted_usd) : 0;
  const spent = usage ? moneyValue(usage.credit_used_usd) : 0;
  const remaining = usage ? moneyValue(usage.credit_remaining_usd) : 0;
  const usedPct =
    granted > 0 ? Math.min(100, Math.max(0, (spent / granted) * 100)) : 0;
  const exhausted = usage?.credit_exhausted ?? false;
  const requestedAmount = moneyValue(creditAmount);
  const minimumAmount = moneyValue(purchaseConfig?.minimum_amount_usd);
  const maximumAmount = moneyValue(purchaseConfig?.maximum_amount_usd);
  const billingPlan = usage?.billing_plan ?? "free";
  const isPro = billingPlan === "pro";
  const isComplimentaryPro = usage?.billing_plan_complimentary ?? false;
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
      setSubscriptionError(errorMessage(e));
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
      setSubscriptionError(errorMessage(e));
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
      setSubscriptionError(errorMessage(e));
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
      setCheckoutError(errorMessage(e));
      setCheckingOut(false);
    }
  };

  return (
    <div className="px-6 py-6">
      <h1 className="mb-6 text-xl font-medium">Usage</h1>

      {error && (
        <div className="mb-6 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {usage === null && !error ? (
        <div className="text-sm text-muted-foreground">Loading…</div>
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
                className="shrink-0 border-primary bg-primary text-primary-foreground hover:border-primary hover:bg-primary/90"
              >
                <Plus className="mr-1 h-4 w-4" />
                Buy Credits
              </Button>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div>
                <div className="text-4xl font-medium tracking-[-0.03em]">
                  {formatUsd(remaining)}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  Remaining Of {formatUsd(granted)} Granted
                </div>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className={exhausted ? "h-full rounded-full bg-destructive" : "h-full rounded-full bg-brand"}
                  style={{ width: `${usedPct}%` }}
                />
              </div>
              <div className="text-xs text-muted-foreground">
                {formatUsd(spent)} Spent ({usedPct.toFixed(1)}%)
                {usage.next_credit_expiration_at
                  ? ` · Expires ${formatDate(usage.next_credit_expiration_at)}`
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
                  Add Credits To Resume Requests
                </Button>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="inline-flex items-center gap-1.5">
                Plans
                <HelpTooltip label="About Plans">Choose a plan.</HelpTooltip>
              </CardTitle>
            </CardHeader>
            <CardContent>
              {/* The same three cards as dari.dev/pricing: one grid, a rule between plans, and the
                  current plan under the mint edge. */}
              <div className="grid divide-y divide-border border border-border lg:grid-cols-3 lg:divide-x lg:divide-y-0">
                <div
                  className={`flex min-h-80 flex-col p-6 ${
                    isPro ? "" : "bg-muted/50 shadow-[inset_0_2px_0_hsl(var(--brand))]"
                  }`}
                >
                  <div
                    className={`font-mono text-[10px] font-medium uppercase tracking-[0.14em] ${
                      isPro ? "text-faint" : "text-brand"
                    }`}
                  >
                    Gateway
                  </div>
                  <div className="mt-3 flex items-baseline gap-1.5">
                    <span className="text-4xl font-medium tracking-[-0.03em]">$0</span>
                    <span className="text-sm text-muted-foreground">/mo</span>
                  </div>
                  <p className="mt-3 text-[13px] leading-relaxed text-muted-foreground">
                    Pool your Claude and Codex subscriptions, fall back to your own
                    API keys, or use Dari Managed Billing.
                  </p>
                  <PlanFeatures items={["Personal Subscriptions", "Managed Billing", "Your Provider Keys", "No Autorouting"]} />
                  <Button type="button" variant="outline" disabled={isPro} className="mt-6">
                    {isPro ? "Included" : "Current Plan"}
                  </Button>
                </div>

                <div
                  className={`flex min-h-80 flex-col p-6 ${
                    isPro ? "bg-muted/50 shadow-[inset_0_2px_0_hsl(var(--brand))]" : ""
                  }`}
                >
                  <div
                    className={`font-mono text-[10px] font-medium uppercase tracking-[0.14em] ${
                      isPro ? "text-brand" : "text-faint"
                    }`}
                  >
                    {isComplimentaryPro ? "[Complimentary] Autorouting" : "Autorouting"}
                  </div>
                  <div className="mt-3 flex items-baseline gap-1.5">
                    <span className="text-4xl font-medium tracking-[-0.03em]">$20</span>
                    <span className="text-sm text-muted-foreground">/mo for individuals</span>
                  </div>
                  <p className="mt-3 text-[13px] leading-relaxed text-muted-foreground">
                    The auto-router picks a model and thinking level for every
                    request.
                  </p>
                  <PlanFeatures items={["Everything In Gateway", "Unlimited Routing In Your Agents", "Auto Router API At 1¢ Per Decision"]} />
                  <div className="mt-6 flex flex-col gap-3">
                    {subscriptionError && (
                      <div className="rounded-md border border-destructive/50 bg-destructive/10 p-2 text-xs text-destructive-foreground">
                        {subscriptionError}
                      </div>
                    )}
                    {isPro && subscriptionCanceling && (
                      <div className="rounded-md border border-border bg-muted/40 p-2 text-xs text-muted-foreground">
                        Cancellation Scheduled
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
                      {isPro
                        ? proActionLabel
                        : subscribing
                          ? "Starting..."
                          : "Start Autorouting"}
                    </Button>
                  </div>
                </div>

                <div className="flex min-h-80 flex-col p-6">
                  <div className="font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-faint">
                    Teams And Enterprise
                  </div>
                  <div className="mt-3 text-4xl font-medium tracking-[-0.03em]">Custom</div>
                  <p className="mt-3 text-[13px] leading-relaxed text-muted-foreground">
                    Plans for teams, private routing, and dedicated support.
                  </p>
                  <PlanFeatures items={["Private Router", "Volume Pricing", "Dedicated Support"]} />
                  <Button type="button" variant="outline" asChild className="mt-6">
                    <a href={ENTERPRISE_BOOK_CALL_URL}>Contact Us</a>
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

        </div>
      ) : null}
    </div>
  );
}

function PlanFeatures({ items }: { items: readonly string[] }) {
  return (
    <ul className="mt-6 flex flex-1 flex-col border-t border-border text-[13px] text-muted-foreground">
      {items.map((item) => (
        <li key={item} className="border-b border-border/70 py-2.5">{item}</li>
      ))}
    </ul>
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
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          className={cn(DIALOG_CONTENT_CLASS, "max-w-md border border-destructive/50")}
        >
          <div className="flex items-start justify-between gap-4">
            <div>
              <DialogPrimitive.Title className="text-base font-medium text-foreground">
                You're Out Of Credits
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
              className="-mr-2 -mt-2 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="mt-5 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm text-destructive-foreground">
            New billable requests will be rejected until this organization has an
            active credit balance.
          </div>

          <div className="mt-6 flex flex-col gap-2 sm:flex-row sm:justify-end">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onOpenChange(false)}
            >
              Not Now
            </Button>
            {canStartPro && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={startingPro}
                onClick={onStartPro}
              >
                {startingPro ? "Starting Subscription…" : "Start Autorouting"}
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
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(DIALOG_CONTENT_CLASS, "max-w-md")}
        >
          <div className="flex items-center justify-between gap-4">
            <div className="inline-flex items-center gap-1.5">
              <DialogPrimitive.Title className="text-base font-medium text-foreground">
                Buy Dari Credits
              </DialogPrimitive.Title>
              <HelpTooltip label="About Buy Dari Credits">
                Credits are added to {organizationName} after Stripe confirms
                payment.
              </HelpTooltip>
            </div>
            <button
              type="button"
              aria-label="Close"
              onClick={() => onOpenChange(false)}
              disabled={checkingOut}
              className="-my-1 -mr-2 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground disabled:pointer-events-none disabled:opacity-50"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="mt-5 space-y-4">
            {purchaseConfig ? (
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-3">
                  <label htmlFor="credit-amount" className="text-sm font-medium">
                    Credits To Buy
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
              <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-xs text-destructive-foreground">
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
