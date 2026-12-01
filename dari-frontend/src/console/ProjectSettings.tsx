import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { projectType, useProject } from "@/console/ConsoleShell";
import {
  CodeBlock,
  CopyField,
  ErrorNotice,
  PageTitle,
  Panel,
  RedirectUriInputs,
  Row,
  Rows,
  cleanRedirectUris,
} from "@/console/parts";
import {
  disableLinkApp,
  rotateLinkAppSecret,
  updateLinkApp,
  type LinkRegisteredApp,
} from "@/lib/link";
import { errorMessage, formatDate } from "@/lib/utils";

export default function ProjectSettings() {
  const { currentOrg, project, onProjectDeleted } = useProject();
  const navigate = useNavigate();
  const [confirming, setConfirming] = useState<"rotate" | "delete" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [secret, setSecret] = useState<string | null>(null);
  const [typed, setTyped] = useState("");

  function close() {
    setConfirming(null);
    setError(null);
    setTyped("");
  }

  async function act() {
    setBusy(true);
    setError(null);
    try {
      if (confirming === "rotate") {
        const rotated = await rotateLinkAppSecret(currentOrg.id, project.client_id);
        setSecret(rotated.client_secret);
        close();
      } else {
        await disableLinkApp(currentOrg.id, project.client_id);
        onProjectDeleted(project.client_id);
        navigate("/", { replace: true });
      }
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageTitle>Settings</PageTitle>
      <div className="flex flex-col gap-4">
        <Panel title="General">
          <Rows>
            <Row label="Name">
              <NameField key={project.name} />
            </Row>
            <Row label="Type">{projectType(project)}</Row>
            <Row label="Created">{formatDate(project.created_at)}</Row>
          </Rows>
        </Panel>

        <Panel
          title="Credentials"
          help="The client ID is public: it names your app to Dari. The client secret proves your server is your app; keep it on the server."
        >
          <Rows>
            <Row label="Client ID">
              <div className="w-72 max-w-full">
                <CopyField label="Client ID" value={project.client_id} />
              </div>
            </Row>
            <Row label="Client Secret">
              {project.confidential ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => setConfirming("rotate")}
                >
                  Rotate Secret
                </Button>
              ) : (
                <span className="text-muted-foreground">None</span>
              )}
            </Row>
          </Rows>
          {secret ? (
            <div className="space-y-3 border-t border-border p-4">
              <div className="rounded-md border border-warning/40 bg-warning/10 p-3 text-sm text-warning">
                Copy the new client secret now. It is not shown again, and the
                old one has stopped working.
              </div>
              {/* Session replays leave out the secret. */}
              <div className="ph-no-capture">
                <CodeBlock code={`DARI_CLIENT_SECRET=${secret}`} label="Client Secret" />
              </div>
            </div>
          ) : null}
        </Panel>

        <RedirectUrisPanel key={project.redirect_uris.join("\n")} />

        <section className="border border-destructive/40 bg-card">
          <h2 className="px-4 py-3 text-sm font-medium text-destructive-foreground">
            Danger Zone
          </h2>
          <div className="flex flex-col gap-3 border-t border-destructive/40 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="text-sm">
              <div className="font-medium">Delete This Project</div>
              <div className="mt-0.5 text-[13px] text-muted-foreground">
                Every user's connection ends, and the client ID stops working.
              </div>
            </div>
            <Button
              type="button"
              size="sm"
              variant="destructive"
              className="self-start sm:self-auto"
              onClick={() => setConfirming("delete")}
            >
              Delete Project
            </Button>
          </div>
        </section>
      </div>

      <ConfirmDialog
        open={confirming === "rotate"}
        onOpenChange={(open) => (open ? null : close())}
        title="Rotate The Client Secret?"
        description="The current secret stops working at once. Update your server with the new one right away."
        confirmLabel="Rotate Secret"
        confirming={busy}
        onConfirm={() => void act()}
        error={error}
      />
      <ConfirmDialog
        open={confirming === "delete"}
        onOpenChange={(open) => (open ? null : close())}
        title={`Delete ${project.name}?`}
        description="Every user's connection to it ends and cannot be restored. Your app's Connect with Dari button stops working."
        confirmLabel="Delete Project"
        variant="destructive"
        confirming={busy}
        confirmDisabled={typed !== project.name}
        onConfirm={() => void act()}
        error={error}
      >
        <label className="mt-4 block space-y-1.5">
          <span className="text-xs text-faint">Type {project.name} to confirm</span>
          <Input
            value={typed}
            disabled={busy}
            onChange={(event) => setTyped(event.target.value)}
            autoComplete="off"
          />
        </label>
      </ConfirmDialog>
    </>
  );
}

// Saves a change to the project and hands the saved project to the console.
function useSave() {
  const { currentOrg, project, onProjectUpdated } = useProject();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function save(payload: { name?: string; redirect_uris?: string[] }) {
    setBusy(true);
    setError(null);
    try {
      const saved: LinkRegisteredApp = await updateLinkApp(
        currentOrg.id,
        project.client_id,
        payload,
      );
      onProjectUpdated(saved);
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, save };
}

function NameField() {
  const { project } = useProject();
  const [name, setName] = useState(project.name);
  const { busy, error, save } = useSave();
  const changed = name.trim() !== project.name && name.trim() !== "";
  return (
    <form
      className="flex w-80 max-w-full flex-col items-end gap-1"
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        if (changed) void save({ name: name.trim() });
      }}
    >
      <div className="flex w-full gap-2">
        <Input
          aria-label="Project Name"
          value={name}
          maxLength={100}
          disabled={busy}
          onChange={(event) => setName(event.target.value)}
        />
        <Button type="submit" size="sm" variant="outline" className="h-9" disabled={busy || !changed}>
          {busy ? "Saving…" : "Save"}
        </Button>
      </div>
      {error ? (
        <span role="alert" className="text-xs text-destructive-foreground">
          {error}
        </span>
      ) : null}
    </form>
  );
}

function RedirectUrisPanel() {
  const { project } = useProject();
  const [uris, setUris] = useState(project.redirect_uris);
  const { busy, error, save } = useSave();
  const cleaned = cleanRedirectUris(uris);
  const changed =
    cleaned.length > 0 && cleaned.join("\n") !== project.redirect_uris.join("\n");
  return (
    <Panel
      title="Redirect URIs"
      help="Where Dari may send a user back after they connect. Each is https, or http on localhost or 127.0.0.1. A change applies to the next connection."
    >
      <form
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          if (changed) void save({ redirect_uris: cleaned });
        }}
      >
        <div className="space-y-3 p-4">
          <RedirectUriInputs
            value={uris}
            onChange={setUris}
            disabled={busy}
            placeholder="https://myapp.com/dari/callback"
          />
          {error ? <ErrorNotice>{error}</ErrorNotice> : null}
        </div>
        <div className="flex justify-end gap-2 border-t border-border px-4 py-3">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={busy || uris.join("\n") === project.redirect_uris.join("\n")}
            onClick={() => setUris(project.redirect_uris)}
          >
            Reset
          </Button>
          <Button type="submit" size="sm" disabled={busy || !changed}>
            {busy ? "Saving…" : "Save"}
          </Button>
        </div>
      </form>
    </Panel>
  );
}
