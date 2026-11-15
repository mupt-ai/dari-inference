import { useEffect, useMemo, useState } from "react";
import { useLocation } from "react-router-dom";

import {
  LinkDoneStep,
  LinkIntroStep,
  LinkKeyStep,
  LinkLoading,
  LinkNotice,
  LinkRemoveStep,
  LinkSelectStep,
  LinkShareStep,
  LinkSubscriptionStep,
} from "@/components/LinkPopup";
import {
  bootstrapUser,
  type BootstrappedUser,
  type SubscriptionOAuthProvider,
} from "@/lib/auth";
import {
  addLinkKey,
  approveLinkConsent,
  getLinkConsent,
  linkInitialChoice,
  linkReturn,
  linkStartsAtShare,
  parseLinkAuthorizeRequest,
  postLinkStep,
  removeLinkPlan,
  type LinkConsent,
  type LinkConsentPlan,
  type LinkKeyProvider,
  type LinkResult,
} from "@/lib/link";
import { signOut } from "@/lib/supabase";
import { errorMessage } from "@/lib/utils";

type Account = { user: BootstrappedUser; organizationId: string };

type Step =
  | { kind: "intro" }
  | { kind: "select" }
  | { kind: "subscription"; provider: SubscriptionOAuthProvider }
  | { kind: "key"; provider: LinkKeyProvider }
  | { kind: "share" }
  | { kind: "remove"; plan: LinkConsentPlan };

// The consent page an app's "Connect with Dari" popup opens, one step at a
// time like the self-hosted popup: what connecting means, what to connect,
// connecting it, then which plans the app may use. It runs outside the app
// shell, in a popup or as a full page.
export default function LinkAuthorize() {
  const location = useLocation();
  const request = useMemo(
    () => parseLinkAuthorizeRequest(new URLSearchParams(location.search)),
    [location.search],
  );
  const [account, setAccount] = useState<Account | null>(null);
  const [consent, setConsent] = useState<LinkConsent | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [step, setStep] = useState<Step>({ kind: "intro" });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [saveHistory, setSaveHistory] = useState(false);
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<LinkResult | null>(null);

  useEffect(() => {
    if (!request) return;
    let cancelled = false;
    (async () => {
      try {
        // Bootstrapping creates the account of someone new to Dari.
        const user = await bootstrapUser();
        // Grants live in the user's own organization, whose router is theirs.
        const organization = user.organizations.find((item) => item.is_personal);
        if (!organization) {
          throw new Error("Your account has no personal organization.");
        }
        const loaded = await getLinkConsent(organization.id, request);
        if (cancelled) return;
        const choice = linkInitialChoice(loaded);
        setAccount({ user, organizationId: organization.id });
        setConsent(loaded);
        setSelected(choice.selected);
        setSaveHistory(choice.saveHistory);
        setStep({ kind: linkStartsAtShare(loaded) ? "share" : "intro" });
      } catch (loadFailure) {
        if (!cancelled) setLoadError(errorMessage(loadFailure));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [request]);

  // Tell the app which step the user is at: connecting a plan, or choosing
  // among the plans they have. Only once Dari accepted the request.
  const event = !consent
    ? null
    : step.kind === "share" || step.kind === "remove"
      ? "choose_plans"
      : "connect_subscription";
  useEffect(() => {
    if (request && event) postLinkStep(request, event);
  }, [request, event]);

  function go(next: Step) {
    setError(null);
    setApiKey("");
    setStep(next);
  }

  function finish(back: LinkResult) {
    if (!request) return;
    const to = linkReturn(request, back, Boolean(window.opener));
    setResult(back);
    if (to.kind === "message") {
      (window.opener as Window).postMessage(to.message, to.targetOrigin);
      window.close();
    } else {
      window.location.assign(to.url);
    }
  }

  const deny = () => finish({ error: "access_denied" });

  // A plan the user just connected joins the list, ticked when the app can use it.
  function connected(plan: LinkConsentPlan) {
    setConsent((current) =>
      current
        ? { ...current, plans: [...current.plans.filter((item) => item.id !== plan.id), plan] }
        : current,
    );
    if (plan.usable) setSelected((current) => new Set(current).add(plan.id));
    go({ kind: "share" });
  }

  async function subscriptionConnected(credentialId: string) {
    if (!request || !account) return;
    try {
      const loaded = await getLinkConsent(account.organizationId, request);
      setConsent(loaded);
      if (loaded.plans.some((plan) => plan.id === credentialId && plan.usable)) {
        setSelected((current) => new Set(current).add(credentialId));
      }
      go({ kind: "share" });
    } catch (reloadError) {
      // The plan is connected; only the list is stale.
      go({ kind: "share" });
      setError(errorMessage(reloadError));
    }
  }

  async function addKey(provider: LinkKeyProvider) {
    if (!account || !apiKey.trim()) return;
    setBusy(true);
    setError(null);
    try {
      connected(await addLinkKey(account.organizationId, provider.id, apiKey.trim()));
    } catch (keyError) {
      setError(errorMessage(keyError));
    } finally {
      setBusy(false);
    }
  }

  async function remove(plan: LinkConsentPlan) {
    if (!account || !consent) return;
    setBusy(true);
    setError(null);
    try {
      await removeLinkPlan(account.organizationId, plan.id);
      const plans = consent.plans.filter((item) => item.id !== plan.id);
      setConsent({ ...consent, plans });
      setSelected((current) => {
        const next = new Set(current);
        next.delete(plan.id);
        return next;
      });
      go({ kind: plans.length > 0 ? "share" : "select" });
    } catch (removeError) {
      setError(errorMessage(removeError));
    } finally {
      setBusy(false);
    }
  }

  async function allow() {
    if (!request || !account || !consent) return;
    setBusy(true);
    setError(null);
    try {
      const usable = new Set(consent.plans.filter((plan) => plan.usable).map((plan) => plan.id));
      const code = await approveLinkConsent(account.organizationId, request, {
        credentialIds: [...selected].filter((id) => usable.has(id)),
        // The popup does not set a limit; an update keeps the grant's.
        budget: consent.grant?.budget ?? [],
        saveHistory,
      });
      finish({ code });
    } catch (approveError) {
      setError(errorMessage(approveError));
      setBusy(false);
    }
  }

  // Approving is one click, so the page never works inside another site's frame.
  if (window.top !== window.self) {
    return (
      <LinkNotice title="Open Dari In Its Own Window">
        This page cannot be shown inside another site.
      </LinkNotice>
    );
  }
  if (!request) {
    return (
      <LinkNotice title="Invalid Link Request">
        Go back to the app and start connecting again.
      </LinkNotice>
    );
  }
  // An app or redirect URI Dari does not know gets nothing sent back.
  if (loadError) return <LinkNotice title="Cannot Connect">{loadError}</LinkNotice>;
  if (!account || !consent) return <LinkLoading />;
  if (result) {
    return "code" in result ? (
      <LinkDoneStep appName={consent.app.name} updated={consent.grant !== null} />
    ) : (
      <LinkNotice title={`Returning To ${consent.app.name}`}>
        You can close this window.
      </LinkNotice>
    );
  }

  // Back from choosing what to connect: to the plans, or to the start.
  const backFromSelect = () =>
    go({ kind: consent.plans.length > 0 ? "share" : "intro" });

  switch (step.kind) {
    case "intro":
      return (
        <LinkIntroStep
          consent={consent}
          onContinue={() => go({ kind: "select" })}
          onClose={deny}
        />
      );
    case "select":
      return (
        <LinkSelectStep
          consent={consent}
          onSubscription={(provider) => go({ kind: "subscription", provider })}
          onKey={(provider) => go({ kind: "key", provider })}
          onBack={backFromSelect}
          onClose={deny}
        />
      );
    case "subscription":
      return (
        <LinkSubscriptionStep
          key={step.provider}
          organizationId={account.organizationId}
          kind={step.provider}
          onSaved={(credential) => void subscriptionConnected(credential.id)}
          onBack={() => go({ kind: "select" })}
          onClose={deny}
        />
      );
    case "key":
      return (
        <LinkKeyStep
          appName={consent.app.name}
          provider={step.provider}
          apiKey={apiKey}
          submitting={busy}
          error={error}
          onKeyChange={setApiKey}
          onSubmit={() => void addKey(step.provider)}
          onBack={() => go({ kind: "select" })}
          onClose={deny}
        />
      );
    case "remove":
      return (
        <LinkRemoveStep
          plan={step.plan}
          removing={busy}
          error={error}
          onRemove={() => void remove(step.plan)}
          onBack={() => go({ kind: "share" })}
          onClose={deny}
        />
      );
    case "share":
      return (
        <LinkShareStep
          request={request}
          consent={consent}
          email={account.user.email}
          selected={selected}
          saveHistory={saveHistory}
          submitting={busy}
          error={error}
          onToggle={(id) =>
            setSelected((current) => {
              const next = new Set(current);
              if (!next.delete(id)) next.add(id);
              return next;
            })
          }
          onSaveHistoryChange={setSaveHistory}
          onRemove={(plan) => go({ kind: "remove", plan })}
          onConnectAnother={() => go({ kind: "select" })}
          onSwitchAccount={() => void signOut()}
          onAllow={() => void allow()}
          onDeny={deny}
        />
      );
  }
}
