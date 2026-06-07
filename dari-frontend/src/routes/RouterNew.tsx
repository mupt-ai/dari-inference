import { useState, type FormEvent } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { ArrowLeft, Plus } from "lucide-react";

import {
  RouterProviderKeysFields,
  RouterSectionHeader,
} from "@/components/RouterFormSections";
import { RouterModelChecklist } from "@/components/RouterModelChecklist";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { createRouter } from "@/lib/auth";
import type { AppContext } from "@/routes/AppLayout";
import { providerForModel } from "@/routes/routerModels";

export default function RouterNew() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [name, setName] = useState("Production Router");
  const [models, setModels] = useState<string[]>([]);
  const [providerKeys, setProviderKeys] = useState<Record<string, string>>({});
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const providers = [...new Set(models.map(providerForModel))];

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim() || models.length === 0) return;
    setCreating(true);
    setError(null);
    try {
      const router = await createRouter(ctx.currentOrg.id, {
        name: name.trim(),
        enabled_models: models,
        provider_keys: Object.fromEntries(
          providers.map((provider) => [provider, providerKeys[provider]?.trim() ?? ""])
        ),
      });
      navigate(`/routers/${router.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setCreating(false);
    }
  }

  return (
    <div className="px-6 py-6">
      <Link to="/routers" className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="h-4 w-4" />
        Routers
      </Link>

      <form id="router-settings-form" onSubmit={handleSubmit} className="contents" />

      <div className="sticky top-0 z-20 -mx-6 mb-6 flex items-start justify-between gap-4 border-b border-border bg-background/95 px-6 py-3 backdrop-blur supports-[backdrop-filter]:bg-background/80">
        <div className="min-w-0">
          <h1 className="text-xl font-medium">Create Router</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Select models and add provider keys scoped to this router.
          </p>
        </div>
        <Button
          type="submit"
          form="router-settings-form"
          size="sm"
          disabled={creating || !name.trim() || models.length === 0}
          className="shrink-0"
        >
          {creating ? (
            "Creating…"
          ) : (
            <>
              <Plus className="mr-1 h-4 w-4" />
              Create
            </>
          )}
        </Button>
      </div>

      <div>
        <RouterSectionHeader title="Settings" description="Name this router." />
        <Input
          form="router-settings-form"
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="Router name"
          disabled={creating}
          className="h-8 px-2 text-sm"
        />

        <Separator className="my-6" />

        <RouterSectionHeader title="Models" description="Choose the models this router can serve." />
        <RouterModelChecklist value={models} onChange={setModels} disabled={creating} />

        <Separator className="my-6" />

        <RouterSectionHeader
          title="Keys"
          description="Enter a provider key for every enabled provider. Keys are stored encrypted and scoped to this router."
        />
        <RouterProviderKeysFields
          providers={providers}
          providerKeys={providerKeys}
          onProviderKeysChange={setProviderKeys}
          disabled={creating}
          formId="router-settings-form"
        />

        {error && (
          <div className="mt-4 border border-destructive/50 bg-destructive/10 p-3 text-sm">
            {error}
          </div>
        )}
      </div>
    </div>
  );
}
