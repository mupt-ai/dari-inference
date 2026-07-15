import {
  useEffect,
  useMemo,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import {
  Link,
  useNavigate,
  useOutletContext,
  useSearchParams,
} from "react-router-dom";
import { ArrowLeft, ArrowRight, CircleHelp, Plus, Trash2 } from "lucide-react";

import { TabButton } from "@/components/TabButton";
import { ThinkingLevelCheckboxes } from "@/components/ThinkingLevelCheckboxes";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import {
  createCredential,
  createCustomRouterModel,
  deleteCredential,
  deleteCustomRouterModel,
  listCredentials,
  type OrganizationCredential,
  type RouterModel,
} from "@/lib/auth";
import { validateCredentialName } from "@/lib/credentials";
import type { ReasoningEffort } from "@/lib/reasoning";
import { errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

const STEPS = [
  { key: "endpoint", label: "Endpoint" },
  { key: "credential", label: "Credential" },
  { key: "pricing", label: "Pricing" },
] as const;
const VIEW_STEPS = [STEPS[0], STEPS[2]] as const;

const DECIMAL_PATTERN = /^\d*(?:\.\d*)?$/;
const INTEGER_PATTERN = /^\d*$/;

type StepKey = (typeof STEPS)[number]["key"];
type FormMode = "create" | "edit" | "view";

export default function ModelNew() {
  return <ModelFormPage mode="create" />;
}

export function ModelEdit() {
  const ctx = useOutletContext<AppContext>();
  const [searchParams] = useSearchParams();
  const modelId = searchParams.get("model") ?? "";
  const { groups, error } = useRouterModelCatalog(ctx.currentOrg.id);
  const model = useMemo(() => {
    if (!groups || !modelId) return null;
    return (
      groups
        .flatMap((group) => group.models)
        .find((item) => item.custom && item.id === modelId) ?? null
    );
  }, [groups, modelId]);

  if (!modelId) {
    return <ModelLookupMessage title="Missing Model" />;
  }
  if (error) {
    return <ModelLookupMessage title="Could Not Load Model" body={error} />;
  }
  if (groups === null) {
    return <ModelLookupMessage title="Loading Model…" />;
  }
  if (!model) {
    return <ModelLookupMessage title="Model Not Found" />;
  }

  return <ModelFormPage key={model.id} mode="edit" initialModel={model} />;
}

export function ModelView() {
  const ctx = useOutletContext<AppContext>();
  const [searchParams] = useSearchParams();
  const modelId = searchParams.get("model") ?? "";
  const { groups, error } = useRouterModelCatalog(ctx.currentOrg.id);
  const model = useMemo(() => {
    if (!groups || !modelId) return null;
    return (
      groups
        .flatMap((group) => group.models)
        .find((item) => !item.custom && item.id === modelId) ?? null
    );
  }, [groups, modelId]);

  if (!modelId) return <ModelLookupMessage title="Missing Model" />;
  if (error) {
    return <ModelLookupMessage title="Could Not Load Model" body={error} />;
  }
  if (groups === null) return <ModelLookupMessage title="Loading Model…" />;
  if (!model) return <ModelLookupMessage title="Model Not Found" />;

  return <ModelFormPage key={model.id} mode="view" initialModel={model} />;
}

function ModelFormPage({
  mode,
  initialModel,
}: {
  mode: FormMode;
  initialModel?: RouterModel;
}) {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const initial = initialModelState(initialModel);
  const [step, setStep] = useState<StepKey>("endpoint");
  const [provider, setProvider] = useState(initial.provider);
  const [modelSlug, setModelSlug] = useState(initial.modelSlug);
  const [displayName, setDisplayName] = useState(initial.displayName);
  const [nativeModelId, setNativeModelId] = useState(initial.nativeModelId);
  const [baseUrl, setBaseUrl] = useState(initial.baseUrl);
  const [contextWindow, setContextWindow] = useState(initial.contextWindow);
  const [thinkingLevels, setThinkingLevels] = useState(initial.thinkingLevels);
  const [credentialMode, setCredentialMode] = useState<"existing" | "new">(
    "existing"
  );
  const [credentials, setCredentials] = useState<OrganizationCredential[] | null>(
    null
  );
  const [credentialId, setCredentialId] = useState(initial.credentialId);
  const [credentialName, setCredentialName] = useState("ACME_API_KEY");
  const [credentialValue, setCredentialValue] = useState("");
  const [inputPrice, setInputPrice] = useState(initial.inputPrice);
  const [outputPrice, setOutputPrice] = useState(initial.outputPrice);
  const [cachedInputPrice, setCachedInputPrice] = useState(
    initial.cachedInputPrice
  );
  const [cacheWritePrice, setCacheWritePrice] = useState(initial.cacheWritePrice);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const editing = mode === "edit";
  const creating = mode === "create";
  const viewing = mode === "view";
  const steps = viewing ? VIEW_STEPS : STEPS;

  useEffect(() => {
    if (viewing) {
      setCredentials([]);
      setError(null);
      return;
    }
    let cancelled = false;
    setCredentials(null);
    setError(null);
    listCredentials(ctx.currentOrg.id)
      .then((items) => {
        if (cancelled) return;
        const organizationSecrets = items.filter(
          (credential) =>
            credential.credential_scope === "organization" &&
            credential.credential_kind === "secret"
        );
        setCredentials(organizationSecrets);
        setCredentialId((current) =>
          initial.credentialId &&
          organizationSecrets.some((item) => item.id === initial.credentialId)
            ? initial.credentialId
            : current || organizationSecrets[0]?.id || ""
        );
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, initial.credentialId, viewing]);

  const credentialOptions = useMemo(
    () =>
      (credentials ?? []).map((credential) => ({
        value: credential.id,
        label: `${credential.name} · ${credential.id}`,
      })),
    [credentials]
  );

  const stepIndex = steps.findIndex((item) => item.key === step);
  const nextStep = steps[Math.min(stepIndex + 1, steps.length - 1)].key;
  const previousStep = steps[Math.max(stepIndex - 1, 0)].key;
  const normalizedProvider = provider.trim();
  const normalizedModelSlug = modelSlug.trim();
  const dariModelId = `${normalizedProvider}/${normalizedModelSlug}`;
  const endpointValid = Boolean(
    normalizedProvider &&
      normalizedModelSlug &&
      displayName.trim() &&
      nativeModelId.trim() &&
      baseUrl.trim() &&
      positiveInteger(contextWindow)
  );
  const credentialValid =
    credentialMode === "existing"
      ? Boolean(credentialId.trim())
      : Boolean(!validateCredentialName(credentialName) && credentialValue.trim());
  const pricesValid = pricingValid(
    inputPrice,
    outputPrice,
    cachedInputPrice,
    cacheWritePrice
  );
  const canSave = endpointValid && credentialValid && pricesValid;
  const currentStepValid =
    step === "endpoint"
      ? endpointValid
      : step === "credential"
        ? credentialValid
        : pricesValid;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving || viewing) return;
    if (creating && step !== "pricing") {
      if (currentStepValid) setStep(nextStep);
      return;
    }
    if (!canSave) return;
    setSaving(true);
    setError(null);
    let createdCredentialName: string | null = null;
    try {
      const credential =
        credentialMode === "new"
          ? await createCredential(ctx.currentOrg.id, {
              name: credentialName,
              value: credentialValue,
            })
          : null;
      createdCredentialName = credential?.name ?? null;
      await createCustomRouterModel(ctx.currentOrg.id, {
        id: dariModelId,
        provider: normalizedProvider,
        provider_label: initialModel?.provider_label ?? undefined,
        display_name: displayName.trim(),
        native_model_id: nativeModelId.trim(),
        base_url: baseUrl.trim(),
        credential_id: credential?.id ?? credentialId,
        context_window: Number(contextWindow),
        supported_thinking_levels:
          thinkingLevels.length > 0 ? thinkingLevels : null,
        cost: {
          input: Number(inputPrice),
          output: Number(outputPrice),
          cached_input: optionalDecimal(cachedInputPrice),
          cache_write: optionalDecimal(cacheWritePrice),
        },
      });
      navigate("/models");
    } catch (e) {
      if (createdCredentialName) {
        await deleteCredential(ctx.currentOrg.id, createdCredentialName).catch(
          () => undefined
        );
      }
      setError(errorMessage(e));
      setSaving(false);
    }
  }

  async function handleDelete() {
    if (!initialModel || deleting) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await deleteCustomRouterModel(ctx.currentOrg.id, initialModel.id);
      navigate("/models");
    } catch (e) {
      setDeleteError(errorMessage(e));
      setDeleting(false);
    }
  }

  function setDecimalValue(setter: (value: string) => void, value: string) {
    if (DECIMAL_PATTERN.test(value)) setter(value);
  }

  return (
    <div className="px-6 py-6">
      <Link
        to="/models"
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        Models
      </Link>

      <form id="model-form" onSubmit={handleSubmit} className="contents" />

      <div className="sticky top-0 z-20 -mx-6 mb-4 flex flex-col gap-4 border-b border-border bg-background/95 px-6 py-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-xl font-medium">
            {viewing ? "View Model" : editing ? "Edit Model" : "Add Model"}
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {creating
              ? `Step ${stepIndex + 1} of ${steps.length}: ${steps[stepIndex].label}`
              : viewing
                ? "Review endpoint capabilities and pricing."
                : "Configure endpoint, credential, and pricing."}
          </p>
        </div>
        {creating ? (
          <div className="flex shrink-0 items-center gap-2">
            {stepIndex > 0 ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setStep(previousStep)}
                disabled={viewing || saving}
              >
                Back
              </Button>
            ) : null}
            {step === "pricing" ? (
              <Button
                type="submit"
                form="model-form"
                size="sm"
                disabled={!canSave || saving}
              >
                <Plus className="mr-1 h-4 w-4" />
                {saving ? "Creating…" : "Create Model"}
              </Button>
            ) : (
              <Button
                type="submit"
                form="model-form"
                size="sm"
                disabled={!currentStepValid || saving}
              >
                Next
                <ArrowRight className="ml-1 h-4 w-4" />
              </Button>
            )}
          </div>
        ) : editing ? (
          <Button
            type="submit"
            form="model-form"
            size="sm"
            disabled={!canSave || saving}
            className="w-fit shrink-0"
          >
            {saving ? "Saving…" : "Save"}
          </Button>
        ) : null}
      </div>

      <div className="mb-6 flex gap-6 border-b border-border">
        {steps.map((item, index) => (
          <TabButton
            key={item.key}
            active={item.key === step}
            disabled={saving || (creating && index > stepIndex)}
            onClick={() => {
              if (!creating || index <= stepIndex) setStep(item.key);
            }}
          >
            {index + 1}. {item.label}
          </TabButton>
        ))}
      </div>

      {step === "endpoint" ? (
        <section className="w-full max-w-2xl space-y-4">
          <div>
            <h2 className="text-sm font-medium">Endpoint</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Tell Dari what model ID to expose and where to send requests.
            </p>
          </div>
          <Field
            label="Provider Slug"
            hint="Namespace for this provider. Use a unique slug like acme; do not use openai, anthropic, or fireworks."
          >
            <Input
              value={provider}
              onChange={(event) => setProvider(event.target.value)}
              disabled={editing || saving}
              readOnly={viewing}
              className="h-8 px-2 font-mono text-sm"
            />
          </Field>
          <Field
            label="Model Slug"
            hint="Short model name inside this provider namespace, e.g. qwen3-coder."
          >
            <Input
              value={modelSlug}
              onChange={(event) => setModelSlug(event.target.value)}
              disabled={editing || saving}
              readOnly={viewing}
              className="h-8 px-2 font-mono text-sm"
            />
          </Field>
          <div className="border border-border bg-muted/20 p-3 text-xs text-muted-foreground">
            <span className="uppercase tracking-widest">Dari Model ID</span>{" "}
            <code className="text-foreground">{dariModelId}</code>
          </div>
          <Field
            label="Display Name"
            hint="Human-readable name shown in the dashboard."
          >
            <Input
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
              disabled={saving}
              readOnly={viewing}
              className="h-8 px-2 text-sm"
            />
          </Field>
          <Field
            label="Provider Model ID"
            hint="Exact model string your endpoint expects in the OpenAI-compatible request body."
          >
            <Input
              value={nativeModelId}
              onChange={(event) => setNativeModelId(event.target.value)}
              disabled={saving}
              readOnly={viewing}
              className="h-8 px-2 font-mono text-sm"
            />
          </Field>
          <Field
            label="Base URL"
            hint="HTTPS base URL for the OpenAI-compatible endpoint, usually ending in /v1."
          >
            <Input
              value={baseUrl}
              onChange={(event) => setBaseUrl(event.target.value)}
              disabled={saving}
              readOnly={viewing}
              placeholder={viewing ? "Provider Default" : undefined}
              className="h-8 px-2 font-mono text-sm"
            />
          </Field>
          <Field
            label="Context Window"
            hint="Maximum combined input and output tokens accepted by this model."
          >
            <Input
              value={contextWindow}
              onChange={(event) => {
                if (INTEGER_PATTERN.test(event.target.value)) {
                  setContextWindow(event.target.value);
                }
              }}
              inputMode="numeric"
              disabled={saving}
              readOnly={viewing}
              className="h-8 px-2 font-mono text-sm"
            />
          </Field>
          <div className="space-y-1.5">
            <div className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
              Supported Thinking Levels
              <HelpTooltip label="Supported Thinking Levels Help">
                Select every reasoning level this endpoint accepts. Leave all
                unchecked to use provider metadata.
              </HelpTooltip>
            </div>
            <ThinkingLevelCheckboxes
              value={thinkingLevels}
              onChange={setThinkingLevels}
              disabled={saving}
              readOnly={viewing}
            />
          </div>
        </section>
      ) : null}

      {step === "credential" ? (
        <section className="w-full max-w-2xl space-y-4">
          <div>
            <h2 className="text-sm font-medium">Credential</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Pick the encrypted org credential Dari should use for this provider.
            </p>
          </div>
          <div className="flex gap-6 border-b border-border">
            <TabButton
              active={credentialMode === "existing"}
              disabled={saving}
              onClick={() => setCredentialMode("existing")}
            >
              Existing Credential
            </TabButton>
            <TabButton
              active={credentialMode === "new"}
              disabled={saving}
              onClick={() => setCredentialMode("new")}
            >
              Create Credential
            </TabButton>
          </div>
          {credentialMode === "existing" ? (
            <Field
              label="Credential"
              hint="Select an encrypted org credential by its stable API ID."
            >
              <DropdownSelect
                value={credentialId}
                onValueChange={setCredentialId}
                options={credentialOptions}
                ariaLabel="Select Credential"
                disabled={
                  saving || credentials === null || credentialOptions.length === 0
                }
                placeholder={
                  credentials === null ? "Loading Credentials…" : "No Credentials"
                }
                className="h-8 px-2 font-mono text-sm"
              />
            </Field>
          ) : (
            <div className="grid gap-3">
              <Field
                label="Credential Name"
                hint="Display name for humans and API clients, e.g. ACME_API_KEY."
              >
                <Input
                  value={credentialName}
                  onChange={(event) => setCredentialName(event.target.value)}
                  disabled={saving}
                  className="h-8 px-2 font-mono text-sm"
                />
              </Field>
              <Field
                label="API Key"
                hint="Stored encrypted. Dari uses it only when routers call this provider."
              >
                <Input
                  type="password"
                  value={credentialValue}
                  onChange={(event) => setCredentialValue(event.target.value)}
                  placeholder="sk-..."
                  disabled={saving}
                  className="h-8 px-2 font-mono text-sm"
                />
              </Field>
            </div>
          )}
        </section>
      ) : null}

      {step === "pricing" ? (
        <section className="w-full max-w-2xl space-y-4">
          <div>
            <h2 className="text-sm font-medium">Pricing</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Pricing powers routing estimates only. This is not billing.
            </p>
          </div>
          <div className="grid gap-3">
            <Field label="Input Price" hint="Dollars per million input tokens.">
              <Input
                value={inputPrice}
                onChange={(event) =>
                  setDecimalValue(setInputPrice, event.target.value)
                }
                inputMode="decimal"
                disabled={saving}
                readOnly={viewing}
                className="h-8 px-2 text-sm"
              />
            </Field>
            <Field label="Output Price" hint="Dollars per million output tokens.">
              <Input
                value={outputPrice}
                onChange={(event) =>
                  setDecimalValue(setOutputPrice, event.target.value)
                }
                inputMode="decimal"
                disabled={saving}
                readOnly={viewing}
                className="h-8 px-2 text-sm"
              />
            </Field>
            <Field
              label="Cached Input Price"
              hint="Dollars per million cache-read tokens, if the provider reports a separate cached rate."
            >
              <Input
                value={cachedInputPrice}
                onChange={(event) =>
                  setDecimalValue(setCachedInputPrice, event.target.value)
                }
                inputMode="decimal"
                placeholder={viewing ? "Input Rate" : "Unknown"}
                disabled={saving}
                readOnly={viewing}
                className="h-8 px-2 text-sm"
              />
            </Field>
            <Field
              label="Cache Write Price"
              hint="Dollars per million cache-write tokens, if the provider charges separately."
            >
              <Input
                value={cacheWritePrice}
                onChange={(event) =>
                  setDecimalValue(setCacheWritePrice, event.target.value)
                }
                inputMode="decimal"
                placeholder={viewing ? "Input Rate" : "Unknown"}
                disabled={saving}
                readOnly={viewing}
                className="h-8 px-2 text-sm"
              />
            </Field>
          </div>
        </section>
      ) : null}

      {editing ? (
        <div className="max-w-2xl">
          <Separator className="my-6" />
          <Button
            type="button"
            variant="destructive"
            size="sm"
            onClick={() => setDeleteOpen(true)}
            disabled={saving || deleting}
          >
            <Trash2 className="mr-2 h-3.5 w-3.5" />
            Delete Model
          </Button>
        </div>
      ) : null}

      {error ? (
        <div className="mt-4 max-w-2xl border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : null}

      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={(open) => {
          if (!deleting) {
            setDeleteOpen(open);
            if (!open) setDeleteError(null);
          }
        }}
        title={`Delete ${displayName || dariModelId}?`}
        description="Routers using this model will lose it. This cannot be undone."
        confirmLabel="Delete"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={deleting}
        onConfirm={handleDelete}
        error={deleteError}
      />
    </div>
  );
}

function initialModelState(model: RouterModel | undefined) {
  if (!model) {
    return {
      provider: "acme",
      modelSlug: "qwen3-coder",
      displayName: "Qwen3 Coder",
      nativeModelId: "Qwen/Qwen3-Coder",
      baseUrl: "https://llm.acme.example/v1",
      credentialId: "",
      contextWindow: "128000",
      inputPrice: "0.20",
      outputPrice: "0.80",
      cachedInputPrice: "",
      cacheWritePrice: "",
      thinkingLevels: [] as ReasoningEffort[],
    };
  }
  const prefix = `${model.provider}/`;
  return {
    provider: model.provider,
    modelSlug: model.id.startsWith(prefix)
      ? model.id.slice(prefix.length)
      : model.id,
    displayName: model.display_name,
    nativeModelId:
      model.native_model_id ??
      (model.id.startsWith(prefix) ? model.id.slice(prefix.length) : model.id),
    baseUrl: model.base_url ?? "",
    credentialId: model.credential_id ?? "",
    contextWindow: model.context_window?.toString() ?? "",
    inputPrice: String(model.cost.input),
    outputPrice: String(model.cost.output),
    cachedInputPrice: model.cost.cached_input?.toString() ?? "",
    cacheWritePrice: model.cost.cache_write?.toString() ?? "",
    thinkingLevels: [...(model.supported_thinking_levels ?? [])],
  };
}

function ModelLookupMessage({
  title,
  body,
}: {
  title: string;
  body?: string;
}) {
  return (
    <div className="px-6 py-6">
      <Link
        to="/models"
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        Models
      </Link>
      <div className="max-w-2xl border border-border bg-card p-4">
        <h1 className="text-sm font-medium">{title}</h1>
        {body ? <p className="mt-2 text-sm text-muted-foreground">{body}</p> : null}
      </div>
    </div>
  );
}

function pricingValid(
  inputPrice: string,
  outputPrice: string,
  cachedInputPrice: string,
  cacheWritePrice: string
): boolean {
  return (
    decimalComplete(inputPrice) &&
    decimalComplete(outputPrice) &&
    decimalOptional(cachedInputPrice) &&
    decimalOptional(cacheWritePrice)
  );
}

function positiveInteger(value: string): boolean {
  const parsed = Number(value);
  return INTEGER_PATTERN.test(value) && Number.isInteger(parsed) && parsed > 0;
}

function decimalComplete(value: string): boolean {
  return value.trim() !== "" && value !== "." && Number.isFinite(Number(value));
}

function decimalOptional(value: string): boolean {
  return value.trim() === "" || decimalComplete(value);
}

function optionalDecimal(value: string): number | null {
  return value.trim() === "" ? null : Number(value);
}

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <label className="grid w-full grid-cols-1 gap-1.5 text-sm">
      <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
        {label}
        {hint ? <HelpTooltip label={`${label} Help`}>{hint}</HelpTooltip> : null}
      </span>
      {children}
    </label>
  );
}

function HelpTooltip({
  children,
  label,
}: {
  children: ReactNode;
  label: string;
}) {
  return (
    <TooltipProvider delayDuration={150}>
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            tabIndex={0}
            aria-label={label}
            className="inline-flex h-4 w-4 cursor-help items-center justify-center text-muted-foreground hover:text-foreground"
          >
            <CircleHelp className="h-3.5 w-3.5" aria-hidden="true" />
          </span>
        </TooltipTrigger>
        <TooltipContent
          side="top"
          className="max-w-xs border-border bg-card text-card-foreground"
        >
          {children}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
