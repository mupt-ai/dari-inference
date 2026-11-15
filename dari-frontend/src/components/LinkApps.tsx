import { useEffect, useState, type FormEvent } from "react";
import { Check, Copy, X } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import {
  disableLinkApp,
  listLinkApps,
  registerLinkApp,
  rotateLinkAppSecret,
  type LinkRegisteredApp,
} from "@/lib/link";
import { copyTextToClipboard, errorMessage, formatDate } from "@/lib/utils";

// Redirect URIs as a developer types them: one per line.
export function parseRedirectUris(value: string): string[] {
  return [...new Set(value.split(/\s+/).filter(Boolean))];
}

// Dari Link apps this organization registered: the developer side of
// Connect with Dari. Registering one gives the client id an app's button uses.
export function LinkApps({
  organizationId,
  canManage,
}: {
  organizationId: string;
  canManage: boolean;
}) {
  const [apps, setApps] = useState<LinkRegisteredApp[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [redirectUris, setRedirectUris] = useState("");
  const [confidential, setConfidential] = useState(false);
  const [registering, setRegistering] = useState(false);
  const [registerError, setRegisterError] = useState<string | null>(null);
  const [issued, setIssued] = useState<LinkRegisteredApp | null>(null);
  const [acting, setActing] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  // Rotate shows the new secret once; disable ends the app's connections.
  async function act(app: LinkRegisteredApp, action: "rotate" | "disable") {
    setActing(app.client_id);
    setActionError(null);
    try {
      if (action === "rotate") {
        setIssued(await rotateLinkAppSecret(organizationId, app.client_id));
      } else {
        await disableLinkApp(organizationId, app.client_id);
        setApps((current) =>
          (current ?? []).map((item) =>
            item.client_id === app.client_id
              ? { ...item, disabled_at: new Date().toISOString() }
              : item,
          ),
        );
      }
    } catch (error) {
      setActionError(errorMessage(error));
    } finally {
      setActing(null);
    }
  }

  useEffect(() => {
    setApps(null);
    setLoadError(null);
    setIssued(null);
    setRegisterError(null);
    if (!canManage) return;
    let cancelled = false;
    listLinkApps(organizationId)
      .then((items) => {
        if (!cancelled) setApps(items);
      })
      .catch((error: unknown) => {
        if (!cancelled) setLoadError(errorMessage(error));
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId, canManage]);

  async function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const uris = parseRedirectUris(redirectUris);
    if (!name.trim() || uris.length === 0) return;
    setRegistering(true);
    setRegisterError(null);
    try {
      const app = await registerLinkApp(organizationId, {
        name: name.trim(),
        redirect_uris: uris,
        confidential,
      });
      setApps((current) => [
        ...(current ?? []),
        { ...app, client_secret: null },
      ]);
      setIssued(app);
      setName("");
      setRedirectUris("");
      setConfidential(false);
    } catch (error) {
      setRegisterError(errorMessage(error));
    } finally {
      setRegistering(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="inline-flex items-center gap-1.5">
          Dari Link Apps
          <HelpTooltip label="About Dari Link Apps">
            Register your app to add a Connect with Dari button. Its users sign
            in to Dari and let your app use their Claude or ChatGPT
            subscriptions; your app gets tokens that route on those plans.
          </HelpTooltip>
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {!canManage ? (
          <p className="text-sm text-muted-foreground">
            Only organization owners and admins can register apps.
          </p>
        ) : (
          <>
            {loadError ? (
              <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
                {loadError}
              </div>
            ) : apps === null ? (
              <div className="text-sm text-muted-foreground">Loading…</div>
            ) : (
              <>
                <LinkAppsTable
                  apps={apps}
                  busy={acting}
                  onRotate={(app) => void act(app, "rotate")}
                  onDisable={(app) => void act(app, "disable")}
                />
                {actionError ? (
                  <p
                    role="alert"
                    className="text-xs text-destructive-foreground"
                  >
                    {actionError}
                  </p>
                ) : null}
              </>
            )}

            {issued ? (
              <IssuedApp app={issued} onDismiss={() => setIssued(null)} />
            ) : null}

            <form onSubmit={register} className="flex flex-col gap-3">
              <div className="grid gap-3 md:grid-cols-2">
                <label htmlFor="link-app-name" className="block space-y-1.5">
                  <span className="text-xs text-faint">App Name</span>
                  <Input
                    id="link-app-name"
                    value={name}
                    maxLength={100}
                    disabled={registering}
                    onChange={(event) => setName(event.target.value)}
                    placeholder="Notes"
                  />
                </label>
                <label
                  htmlFor="link-app-redirect-uris"
                  className="block space-y-1.5"
                >
                  <span className="inline-flex items-center gap-1.5 text-xs text-faint">
                    Redirect URIs
                    <HelpTooltip label="About Redirect URIs" compact>
                      Where Dari may send the user back, one per line. Each is
                      https, or http on localhost.
                    </HelpTooltip>
                  </span>
                  <textarea
                    id="link-app-redirect-uris"
                    value={redirectUris}
                    rows={2}
                    disabled={registering}
                    onChange={(event) => setRedirectUris(event.target.value)}
                    placeholder="https://app.example.com/dari/callback"
                    spellCheck={false}
                    className="min-h-9 w-full resize-y rounded-md border border-input bg-background px-3 py-2 font-mono text-xs outline-none transition-colors placeholder:text-faint focus-visible:border-ring focus-visible:ring-1 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
                  />
                </label>
              </div>
              <label className="inline-flex items-center gap-2 text-[13px]">
                <Checkbox
                  checked={confidential}
                  disabled={registering}
                  onChange={(event) => setConfidential(event.target.checked)}
                />
                <span className="inline-flex items-center gap-1.5">
                  Server App With A Client Secret
                  <HelpTooltip label="About Client Secrets" compact>
                    For an app with a backend. It proves the secret when it
                    exchanges and refreshes tokens, so any number of servers can
                    refresh at once. Leave off for a browser-only or native app.
                  </HelpTooltip>
                </span>
              </label>
              {registerError ? (
                <p role="alert" className="text-xs text-destructive-foreground">
                  {registerError}
                </p>
              ) : null}
              <Button
                type="submit"
                size="sm"
                className="self-start"
                disabled={
                  registering ||
                  !name.trim() ||
                  parseRedirectUris(redirectUris).length === 0
                }
              >
                {registering ? "Registering…" : "Register App"}
              </Button>
            </form>
          </>
        )}
      </CardContent>
    </Card>
  );
}

export function LinkAppsTable({
  apps,
  busy = null,
  onRotate = () => undefined,
  onDisable = () => undefined,
}: {
  apps: LinkRegisteredApp[];
  // The client id of the app an action is running for.
  busy?: string | null;
  onRotate?: (app: LinkRegisteredApp) => void;
  onDisable?: (app: LinkRegisteredApp) => void;
}) {
  const [confirming, setConfirming] = useState<string | null>(null);
  if (apps.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        No apps yet. Register one to get a client id.
      </p>
    );
  }
  return (
    <div className="overflow-x-auto border border-border">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left text-xs font-medium text-faint">
            <th scope="col" className="px-3 py-2 font-medium">
              App
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Client ID
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Type
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Redirect URIs
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Registered
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {apps.map((app) => (
            <tr key={app.client_id}>
              <td className="px-3 py-2 font-medium">{app.name}</td>
              <td className="px-3 py-2">
                <code className="font-mono text-xs text-muted-foreground">
                  {app.client_id}
                </code>
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                {app.confidential ? "Server" : "Public"}
              </td>
              <td className="px-3 py-2">
                {app.redirect_uris.map((uri) => (
                  <code
                    key={uri}
                    className="block break-all font-mono text-xs text-muted-foreground"
                  >
                    {uri}
                  </code>
                ))}
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                {formatDate(app.created_at)}
              </td>
              <td className="px-3 py-2 text-right">
                {app.disabled_at ? (
                  <span className="inline-flex h-5 items-center rounded-sm bg-foreground/[0.07] px-1.5 text-xs text-muted-foreground">
                    Disabled
                  </span>
                ) : (
                  <div className="inline-flex gap-2">
                    {app.confidential && confirming !== app.client_id ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        onClick={() => onRotate(app)}
                      >
                        Rotate Secret
                      </Button>
                    ) : null}
                    {confirming === app.client_id ? (
                      <>
                        {/* Cancel takes Disable's place, so a double click
                            on Disable lands on Cancel, not the confirm. */}
                        <Button
                          type="button"
                          size="sm"
                          variant="destructive"
                          disabled={busy !== null}
                          onClick={() => {
                            setConfirming(null);
                            onDisable(app);
                          }}
                        >
                          Disable And Revoke
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() => setConfirming(null)}
                        >
                          Cancel
                        </Button>
                      </>
                    ) : (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        onClick={() => setConfirming(app.client_id)}
                      >
                        Disable
                      </Button>
                    )}
                  </div>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function IssuedApp({
  app,
  onDismiss,
}: {
  app: LinkRegisteredApp;
  onDismiss: () => void;
}) {
  return (
    <div className="border border-brand/60 bg-card">
      <div className="flex items-center justify-between gap-4 px-4 py-3">
        <h3 className="text-sm font-medium">
          {app.client_secret
            ? "Copy Your Client Secret Now"
            : `${app.name} Registered`}
        </h3>
        <button
          type="button"
          aria-label="Dismiss"
          onClick={onDismiss}
          className="-my-1 -mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <X className="size-4" aria-hidden="true" />
        </button>
      </div>
      <div className="space-y-3 border-t border-border px-4 py-3">
        <CopyField label="Client ID" value={app.client_id} />
        {app.client_secret ? (
          <>
            <CopyField label="Client Secret" value={app.client_secret} />
            <p className="text-xs text-muted-foreground">
              This is the only time the secret is shown. Keep it in your secret
              manager.
            </p>
          </>
        ) : null}
      </div>
    </div>
  );
}

function CopyField({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="space-y-1.5">
      <span className="text-xs text-faint">{label}</span>
      <div className="flex items-stretch gap-2">
        <div
          role="textbox"
          aria-label={label}
          aria-readonly="true"
          tabIndex={0}
          className="min-w-0 flex-1 select-all rounded-md border border-input bg-background px-3 py-2 font-mono text-xs outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <code className="break-all">{value}</code>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-auto shrink-0"
          onClick={async () => {
            if (await copyTextToClipboard(value)) {
              setCopied(true);
              window.setTimeout(() => setCopied(false), 2000);
            }
          }}
        >
          {copied ? (
            <Check className="mr-1.5 size-3 text-brand" aria-hidden="true" />
          ) : (
            <Copy className="mr-1.5 size-3" aria-hidden="true" />
          )}
          {copied ? "Copied" : "Copy"}
          <span className="sr-only" role="status">
            {copied ? `${label} copied` : ""}
          </span>
        </Button>
      </div>
    </div>
  );
}
