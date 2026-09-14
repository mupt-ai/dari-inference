import { useEffect, useRef, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { ArrowLeft, ArrowRight, Check, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { DIALOG_OVERLAY_CLASS } from "@/components/ui/dialog-classes";
import { createApiKey, type IssuedOrganizationApiKey } from "@/lib/auth";
import { ROUTING_URL } from "@/lib/env";
import { defaultRouterEndpointBase } from "@/lib/routingEndpoints";
import { cn, copyTextToClipboard, errorMessage } from "@/lib/utils";

import {
  buildAgentSnippet,
  buildSnippet,
  onboardingSteps,
  type OnboardingPath,
  type AgentTool,
  type SnippetLanguage,
} from "./onboardingConfig";
import {
  CodingAgentsStep,
  FirstRequestStep,
  NextStepsStep,
  RoutingKeyStep,
  WelcomeStep,
} from "./OnboardingSteps";
export {
  isOnboardingDismissed,
  markOnboardingDismissed,
} from "./onboardingStorage";
import { markOnboardingDismissed } from "./onboardingStorage";

export function OnboardingWizard({
  open,
  organizationId,
  canCreateKeys,
  closeRequestCount = 0,
  onDismiss,
}: {
  open: boolean;
  organizationId: string;
  canCreateKeys: boolean;
  closeRequestCount?: number;
  onDismiss: () => void;
}) {
  const navigate = useNavigate();
  const [path, setPath] = useState<OnboardingPath>("agents");
  const steps = onboardingSteps(path);
  const [stepIndex, setStepIndex] = useState(0);
  const [keyLabel, setKeyLabel] = useState("My First Routing Key");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [issued, setIssued] = useState<IssuedOrganizationApiKey | null>(null);
  const [language, setLanguage] = useState<SnippetLanguage>("curl");
  const [agentTool, setAgentTool] = useState<AgentTool>("claude-code");
  const [copiedTarget, setCopiedTarget] = useState<string | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [confirmingClose, setConfirmingClose] = useState(false);
  const mountedRef = useRef(true);
  const closeEpochRef = useRef(0);
  const issuedRef = useRef<IssuedOrganizationApiKey | null>(null);
  issuedRef.current = issued;
  // True once the user has copied the key (directly or via a snippet that
  // embeds it); closing with an uncopied one-time key asks for confirmation.
  const keySavedRef = useRef(false);
  const pendingCloseRef = useRef<(() => void) | null>(null);
  const createRequestRef = useRef(0);

  // A user who already minted a key has onboarded; never auto-reopen into
  // the create-key form (and a duplicate key) after navigation or unmount.
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (issuedRef.current) markOnboardingDismissed(organizationId);
    };
  }, [organizationId]);

  const openRef = useRef(open);
  openRef.current = open;

  // Warn on refresh/tab close while an uncopied one-time key is showing.
  useEffect(() => {
    function handleBeforeUnload(event: BeforeUnloadEvent) {
      if (openRef.current && issuedRef.current && !keySavedRef.current) {
        event.preventDefault();
        event.returnValue = "";
      }
    }
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, []);

  // Parent-requested closes (e.g. routers appeared while the wizard is
  // open) go through the same unsaved-key guard as user dismissals.
  const handledCloseRequestRef = useRef(closeRequestCount);
  useEffect(() => {
    if (closeRequestCount === handledCloseRequestRef.current) return;
    handledCloseRequestRef.current = closeRequestCount;
    if (openRef.current) requestDismiss();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [closeRequestCount]);

  // Reset on close so a reopen starts fresh — the issued key is shown once
  // and must not redisplay on a later open. The epoch invalidates async work
  // still in flight at close time so it can't re-land state afterwards.
  useEffect(() => {
    if (open) return;
    closeEpochRef.current += 1;
    if (issuedRef.current) markOnboardingDismissed(organizationId);
    keySavedRef.current = false;
    pendingCloseRef.current = null;
    setConfirmingClose(false);
    setCreating(false);
    setStepIndex(0);
    setPath("agents");
    setKeyLabel("My First Routing Key");
    setCreateError(null);
    setIssued(null);
    setLanguage("curl");
    setAgentTool("claude-code");
    setCopiedTarget(null);
    setCopyError(null);
  }, [open, organizationId]);

  const step = steps[stepIndex];
  const isLastStep = stepIndex === steps.length - 1;
  // Keyboard-isolate the wizard behind the confirm overlay. React 18's
  // types don't know `inert`, hence the cast.
  const inertWhileConfirming = (
    confirmingClose ? { inert: "" } : {}
  ) as React.HTMLAttributes<HTMLDivElement>;
  const endpointBase = defaultRouterEndpointBase(ROUTING_URL);
  const snippet = buildSnippet(language, endpointBase, issued?.api_key ?? null);
  const agentSnippet = buildAgentSnippet(agentTool);

  async function handleCopy(target: string, value: string) {
    const epoch = closeEpochRef.current;
    setCopyError(null);
    const copied = await copyTextToClipboard(value);
    if (!mountedRef.current || epoch !== closeEpochRef.current) return;
    if (!copied) {
      setCopyError(
        "Could not copy to clipboard. Select the text and copy it manually."
      );
      return;
    }
    if (issuedRef.current && (target === "key" || target === "snippet")) {
      keySavedRef.current = true;
    }
    setCopiedTarget(target);
    window.setTimeout(() => {
      setCopiedTarget((current) => (current === target ? null : current));
    }, 2000);
  }

  function requestDismiss(action: () => void = onDismiss) {
    if (issuedRef.current && !keySavedRef.current) {
      // Keep the first pending action if the confirm is already showing.
      if (!confirmingClose) {
        pendingCloseRef.current = action;
        setConfirmingClose(true);
      }
      return;
    }
    action();
  }

  function cancelConfirmClose() {
    pendingCloseRef.current = null;
    setConfirmingClose(false);
  }

  async function handleCreateKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = keyLabel.trim();
    if (!trimmed || creating) return;
    setCreating(true);
    setCreateError(null);
    const requestId = ++createRequestRef.current;
    const epoch = closeEpochRef.current;
    const live = () => mountedRef.current && epoch === closeEpochRef.current;
    try {
      const result = await createApiKey(organizationId, trimmed, "routing");
      // If the wizard closed or unmounted mid-request the key still exists;
      // it can be revoked or replaced from the API Keys page.
      if (live()) setIssued(result);
    } catch (e) {
      if (live()) setCreateError(errorMessage(e));
    } finally {
      // Only the latest create may clear the busy flag; a stale request
      // settling must not unlock the form while a newer one is in flight.
      if (mountedRef.current && requestId === createRequestRef.current) {
        setCreating(false);
      }
    }
  }

  function clearCopyState() {
    setCopyError(null);
    setCopiedTarget(null);
  }

  function goToStep(index: number) {
    clearCopyState();
    setStepIndex(index);
  }

  function handleFinishTo(path: string) {
    requestDismiss(() => {
      onDismiss();
      navigate(path);
    });
  }

  return (
    <DialogPrimitive.Root
      open={open}
      onOpenChange={(nextOpen) => {
        if (nextOpen || creating) return;
        // Escape/overlay while the confirm overlay is up cancels the
        // confirm rather than queueing another dismiss.
        if (confirmingClose) {
          cancelConfirmClose();
          return;
        }
        requestDismiss();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          className={cn(
            "fixed left-1/2 top-1/2 z-50 w-[calc(100vw-2rem)] max-w-3xl -translate-x-1/2 -translate-y-1/2",
            "max-h-[calc(100dvh-2rem)] overflow-y-auto border border-border bg-card focus:outline-none",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0",
            "data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95"
          )}
        >
          <div {...inertWhileConfirming}>
          <div className="flex items-start justify-between gap-4 border-b border-border px-6 py-4">
            <div>
              <DialogPrimitive.Title className="text-base font-medium text-foreground">
                Get Started With Dari
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="mt-1 text-sm text-muted-foreground">
                Choose how you want to use Dari.
              </DialogPrimitive.Description>
              <p className="mt-1 text-xs uppercase tracking-widest text-muted-foreground md:hidden">
                Step {stepIndex + 1} Of {steps.length}
              </p>
            </div>
            <button
              type="button"
              aria-label="Close Setup Guide"
              onClick={() => {
                if (!creating) requestDismiss();
              }}
              className="-mr-2 -mt-1 inline-flex h-8 w-8 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="flex">
            <aside className="hidden w-48 shrink-0 flex-col gap-1 border-r border-border p-4 md:flex">
              {steps.map((item, index) => {
                const done = index < stepIndex;
                const active = index === stepIndex;
                return (
                  <button
                    key={item.key}
                    type="button"
                    disabled={index > stepIndex || creating}
                    onClick={() => goToStep(index)}
                    aria-current={active ? "step" : undefined}
                    className={cn(
                      "flex items-center gap-2 border-l-2 border-transparent px-3 py-2 text-left text-xs transition-colors",
                      active && "border-brand text-brand",
                      done &&
                        "text-foreground hover:border-border hover:text-foreground",
                      !active && !done && "text-muted-foreground/60"
                    )}
                  >
                    <span className="inline-flex w-5 shrink-0 justify-center font-mono">
                      {done ? (
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        String(index + 1).padStart(2, "0")
                      )}
                    </span>
                    {item.label}
                  </button>
                );
              })}
            </aside>

            <div className="min-w-0 flex-1 p-6">
              {step.key === "welcome" ? <WelcomeStep path={path} onPathChange={setPath} /> : null}

              {step.key === "key" ? (
                <RoutingKeyStep
                  issued={issued}
                  canCreateKeys={canCreateKeys}
                  keyLabel={keyLabel}
                  creating={creating}
                  createError={createError}
                  copied={copiedTarget === "key"}
                  copyError={copyError}
                  onKeyLabelChange={setKeyLabel}
                  onCreateKey={handleCreateKey}
                  onCopy={() => {
                    if (issued) void handleCopy("key", issued.api_key);
                  }}
                  onManualCopy={() => {
                    keySavedRef.current = true;
                  }}
                />
              ) : null}

              {step.key === "request" ? (
                <FirstRequestStep
                  language={language}
                  snippet={snippet}
                  hasIssuedKey={issued !== null}
                  copied={copiedTarget === "snippet"}
                  copyError={copyError}
                  onLanguageChange={(nextLanguage) => {
                    clearCopyState();
                    setLanguage(nextLanguage);
                  }}
                  onCopy={() => void handleCopy("snippet", snippet)}
                />
              ) : null}

              {step.key === "agents" ? (
                <CodingAgentsStep
                  agentTool={agentTool}
                  snippet={agentSnippet}
                  copied={copiedTarget === "agent-snippet"}
                  copyError={copyError}
                  onAgentToolChange={(nextTool) => {
                    clearCopyState();
                    setAgentTool(nextTool);
                  }}
                  onCopy={() =>
                    void handleCopy("agent-snippet", agentSnippet)
                  }
                />
              ) : null}

              {step.key === "next" ? (
                <NextStepsStep
                  canCreateKeys={canCreateKeys}
                  onFinishTo={handleFinishTo}
                />
              ) : null}
            </div>
          </div>

          <div className="flex items-center justify-between gap-2 border-t border-border px-6 py-4">
            <div>
              {!isLastStep ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => requestDismiss()}
                  disabled={creating}
                  className="text-muted-foreground hover:text-foreground"
                >
                  Skip Setup
                </Button>
              ) : null}
            </div>
            <div className="flex gap-2">
              {stepIndex > 0 ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={creating}
                  onClick={() => goToStep(stepIndex - 1)}
                >
                  <ArrowLeft className="mr-1 h-4 w-4" />
                  Back
                </Button>
              ) : null}
              {isLastStep ? (
                <Button type="button" size="sm" onClick={() => requestDismiss()}>
                  Finish
                </Button>
              ) : (
                <Button
                  type="button"
                  size="sm"
                  disabled={creating}
                  onClick={() => goToStep(stepIndex + 1)}
                >
                  Continue
                  <ArrowRight className="ml-1 h-4 w-4" />
                </Button>
              )}
            </div>
          </div>
          </div>
          {confirmingClose ? (
            <div
              role="alertdialog"
              aria-modal="true"
              aria-label="Close Without Copying Your Key?"
              className="absolute inset-0 z-20 flex items-center justify-center bg-black/60 p-6"
            >
              <div className="w-full max-w-md border border-border bg-card p-6">
                <p className="text-base font-medium">
                  Close Without Copying Your Key?
                </p>
                <p className="mt-2 text-sm text-muted-foreground">
                  Your new routing key hasn't been copied and is shown only
                  once — it can't be retrieved later. You can revoke it and
                  create another from the API Keys page.
                </p>
                <div className="mt-5 flex justify-end gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    autoFocus
                    onClick={cancelConfirmClose}
                  >
                    Go Back
                  </Button>
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    onClick={() => {
                      const action = pendingCloseRef.current ?? onDismiss;
                      pendingCloseRef.current = null;
                      setConfirmingClose(false);
                      action();
                    }}
                  >
                    Close Anyway
                  </Button>
                </div>
              </div>
            </div>
          ) : null}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
