import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { envBlock } from "@/console/Connect";
import { useConsole } from "@/console/ConsoleShell";
import {
  CodeBlock,
  ErrorNotice,
  PageTitle,
  RedirectUriInputs,
  cleanRedirectUris,
} from "@/console/parts";
import { registerLinkApp, type LinkRegisteredApp } from "@/lib/link";
import { cn, errorMessage } from "@/lib/utils";

const TYPES = [
  {
    confidential: true,
    label: "Server",
    detail:
      "Your app has a backend. It gets a client secret, and a user's refresh token never rotates.",
  },
  {
    confidential: false,
    label: "Browser Or Native",
    detail:
      "No backend: a single-page, mobile, desktop, or command-line app. It proves itself with PKCE alone.",
  },
] as const;

export default function NewProject() {
  const { currentOrg, projects, onProjectCreated } = useConsole();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [confidential, setConfidential] = useState(true);
  const [redirectUris, setRedirectUris] = useState<string[]>([""]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A server project's secret, shown this once.
  const [created, setCreated] = useState<LinkRegisteredApp | null>(null);

  const uris = cleanRedirectUris(redirectUris);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || uris.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      const project = await registerLinkApp(currentOrg.id, {
        name: name.trim(),
        redirect_uris: uris,
        confidential,
      });
      onProjectCreated(project);
      if (project.client_secret) setCreated(project);
      else navigate(`/projects/${project.client_id}`);
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  if (created) {
    return (
      <div className="mx-auto w-full max-w-2xl px-4 py-6 sm:px-6 sm:py-10">
        <PageTitle>{created.name} Is Ready</PageTitle>
        <section className="border border-border bg-card">
          <h2 className="inline-flex items-center gap-1.5 px-4 py-3 text-sm font-medium">
            Your App's Environment
            <HelpTooltip label="About Your App's Environment">
              Put these in your server's environment. Keep the client secret
              on the server only.
            </HelpTooltip>
          </h2>
          <div className="space-y-3 border-t border-border p-4">
            <div className="rounded-md border border-warning/40 bg-warning/10 p-3 text-sm text-warning">
              Copy the client secret now. It is not shown again; you can rotate
              it in Settings.
            </div>
            {/* Session replays leave out the secret. */}
            <div className="ph-no-capture">
              <CodeBlock
                code={envBlock(created, created.client_secret)}
                label="Environment"
              />
            </div>
          </div>
        </section>
        <Button
          size="sm"
          className="mt-6"
          onClick={() => navigate(`/projects/${created.client_id}`)}
        >
          Continue To Project
        </Button>
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-2xl px-4 py-6 sm:px-6 sm:py-10">
      <PageTitle>New Project</PageTitle>
      <form onSubmit={submit} className="border border-border bg-card">
        <div className="space-y-6 p-4">
          <label className="block space-y-1.5">
            <span className="text-xs text-faint">Organization</span>
            <Input value={currentOrg.name} disabled />
          </label>
          <label className="block space-y-1.5">
            <span className="text-xs text-faint">Project Name</span>
            <Input
              autoFocus
              value={name}
              maxLength={100}
              disabled={busy}
              onChange={(event) => setName(event.target.value)}
              placeholder="My App"
            />
          </label>
          <fieldset className="space-y-1.5">
            <legend className="mb-1.5 text-xs text-faint">Type</legend>
            <div role="radiogroup" aria-label="Type" className="grid gap-2 sm:grid-cols-2">
              {TYPES.map((type) => (
                <button
                  key={type.label}
                  type="button"
                  role="radio"
                  aria-checked={confidential === type.confidential}
                  disabled={busy}
                  onClick={() => setConfidential(type.confidential)}
                  className={cn(
                    "rounded-md border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                    confidential === type.confidential
                      ? "border-foreground/40 bg-foreground/5"
                      : "border-border hover:bg-foreground/5",
                  )}
                >
                  <span className="block text-sm font-medium">{type.label}</span>
                  <span className="mt-1 block text-[13px] text-muted-foreground">
                    {type.detail}
                  </span>
                </button>
              ))}
            </div>
          </fieldset>
          <div className="space-y-1.5">
            <span className="inline-flex items-center gap-1.5 text-xs text-faint">
              Redirect URIs
              <HelpTooltip label="About Redirect URIs" compact>
                Where Dari may send a user back after they connect. Each is
                https, or http on localhost or 127.0.0.1.
              </HelpTooltip>
            </span>
            <RedirectUriInputs
              value={redirectUris}
              onChange={setRedirectUris}
              disabled={busy}
              placeholder={
                confidential ? "https://myapp.com/dari/callback" : "http://127.0.0.1/callback"
              }
            />
          </div>
          {error ? <ErrorNotice>{error}</ErrorNotice> : null}
        </div>
        <div className="flex justify-end gap-2 border-t border-border px-4 py-3">
          {projects.length > 0 ? (
            <Button type="button" variant="outline" size="sm" onClick={() => navigate("/")}>
              Cancel
            </Button>
          ) : null}
          <Button type="submit" size="sm" disabled={busy || !name.trim() || uris.length === 0}>
            {busy ? "Creating…" : "Create Project"}
          </Button>
        </div>
      </form>
    </div>
  );
}
