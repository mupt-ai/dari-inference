import { useEffect, useState } from "react";
import { ChevronRight } from "lucide-react";

import { LinkAlert, LinkList, LinkRow, LinkSheet } from "@/components/link-ui";
import { ProviderLogo } from "@/components/ProviderLogo";
import { Button } from "@/components/ui/button";
import type { LinkPlan } from "@/lib/linkPlans";
import {
  addLinkKey,
  listLinkKeyProviders,
  type LinkKeyProvider,
} from "@/lib/personalEndpoint";
import { errorMessage } from "@/lib/utils";

/**
 * Adding an API key, as Link's: pick whose key it is, then paste it. Dari
 * keeps it; only the user's endpoints and the apps they allow use it.
 */
export function AddKeySheet({
  onAdded,
  onClose,
}: {
  onAdded: (key: LinkPlan) => void;
  onClose: () => void;
}) {
  const [providers, setProviders] = useState<LinkKeyProvider[] | null>(null);
  const [picked, setPicked] = useState<LinkKeyProvider | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listLinkKeyProviders()
      .then((items) => {
        if (!cancelled) setProviders(items);
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (picked) {
    return <KeyStep provider={picked} onAdded={onAdded} onClose={onClose} />;
  }
  return (
    <LinkSheet title="Add An API Key" onClose={onClose}>
      {error ? <LinkAlert>{error}</LinkAlert> : null}
      {providers === null && !error ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : (
        <LinkList>
          {(providers ?? []).map((provider) => (
            <button
              key={provider.id}
              type="button"
              onClick={() => setPicked(provider)}
              className="block w-full text-left transition-colors hover:bg-foreground/5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
            >
              <LinkRow
                icon={
                  <ProviderLogo
                    id={provider.id}
                    name={provider.name}
                    className="size-5"
                  />
                }
                title={provider.name}
              >
                <ChevronRight
                  className="size-3.5 text-faint"
                  aria-hidden="true"
                />
              </LinkRow>
            </button>
          ))}
        </LinkList>
      )}
    </LinkSheet>
  );
}

// One step, as Link's key page: the provider's mark, the key, and Add Key.
function KeyStep({
  provider,
  onAdded,
  onClose,
}: {
  provider: LinkKeyProvider;
  onAdded: (key: LinkPlan) => void;
  onClose: () => void;
}) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function add() {
    if (!value.trim()) {
      setError(`Paste your ${provider.name} API key.`);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      onAdded(await addLinkKey(provider.id, value.trim()));
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  return (
    <LinkSheet
      title={`Add Your ${provider.name} API Key`}
      icon={
        <ProviderLogo
          id={provider.id}
          name={provider.name}
          className="size-6"
        />
      }
      onClose={onClose}
      busy={busy}
      onSubmit={(event) => {
        event.preventDefault();
        void add();
      }}
      footer={
        <Button
          type="submit"
          size="lg"
          disabled={busy}
          className="h-11 w-full text-[15px]"
        >
          {busy ? "Checking Key…" : "Add Key"}
        </Button>
      }
    >
      {error ? <LinkAlert>{error}</LinkAlert> : null}
      <label
        htmlFor="link-api-key"
        className="mb-1.5 mt-4 block text-xs text-faint"
      >
        API Key
      </label>
      <input
        id="link-api-key"
        type="password"
        autoFocus
        autoComplete="off"
        spellCheck={false}
        placeholder="Paste Key"
        value={value}
        disabled={busy}
        onChange={(event) => setValue(event.target.value)}
        className="h-10 w-full rounded-md border border-input bg-background px-3 font-mono text-[13px] text-foreground transition-colors placeholder:font-sans placeholder:text-faint hover:border-foreground/40 focus:border-brand focus:outline focus:outline-1 focus:outline-brand disabled:opacity-50"
      />
      <p className="mt-2 text-xs leading-snug text-faint">
        Dari keeps the key and uses it only for your endpoints and the apps you
        allow.
      </p>
    </LinkSheet>
  );
}
