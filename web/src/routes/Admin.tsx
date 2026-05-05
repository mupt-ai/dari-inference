import { FormEvent, useEffect, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { getAdminOverview, grantAdminCredits, type AdminOverview } from "@/lib/admin";

export default function Admin() {
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [organizationId, setOrganizationId] = useState("");
  const [amountUsd, setAmountUsd] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const load = async () => {
    const next = await getAdminOverview();
    setOverview(next);
  };

  useEffect(() => {
    let cancelled = false;
    getAdminOverview()
      .then((next) => {
        if (!cancelled) setOverview(next);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function handleGrant(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setInfo(null);
    try {
      const grant = await grantAdminCredits({
        organization_id: organizationId.trim(),
        amount_usd: amountUsd.trim(),
        note: note.trim() || null,
      });
      setInfo(`Granted ${formatUsd(grant.amount_usd)} to ${grant.organization_id}.`);
      setAmountUsd("");
      setNote("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="px-6 py-6">
      <div className="mb-6">
        <h1 className="text-xl font-medium">Admin</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Platform users, agents, usage, and credit grants.
        </p>
      </div>

      {error ? (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm text-destructive-foreground">
          {error}
        </div>
      ) : null}
      {info ? (
        <div className="mb-6 border border-brand/60 bg-brand/10 p-3 text-sm text-foreground">
          {info}
        </div>
      ) : null}

      <Card className="mb-6">
        <CardHeader>
          <CardTitle>Grant credits</CardTitle>
          <CardDescription>Add managed-runtime credits to an organization.</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleGrant} className="grid gap-3 md:grid-cols-[1fr_140px_1fr_auto]">
            <Input
              value={organizationId}
              onChange={(e) => setOrganizationId(e.target.value)}
              placeholder="organization id"
              required
            />
            <Input
              value={amountUsd}
              onChange={(e) => setAmountUsd(e.target.value)}
              placeholder="USD"
              inputMode="decimal"
              required
            />
            <Input
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="note (optional)"
            />
            <Button disabled={busy || !organizationId.trim() || !amountUsd.trim()}>
              Grant
            </Button>
          </form>
        </CardContent>
      </Card>

      {!overview ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : (
        <div className="space-y-6">
          <Section title={`Organizations (${overview.organizations.length})`}>
            <Table
              headers={["org", "owner", "credits", "usage", "agents", "sessions"]}
              rows={overview.organizations.map((org) => [
                <button
                  type="button"
                  className="text-left font-mono text-xs text-brand hover:underline"
                  onClick={() => setOrganizationId(org.id)}
                >
                  {org.id}
                  <div className="font-sans text-sm text-foreground">{org.name}</div>
                </button>,
                org.created_by_email,
                formatUsd(org.credit_remaining_usd) + " / " + formatUsd(org.credit_granted_usd),
                formatUsd(org.credit_used_usd),
                org.agent_count,
                org.session_count,
              ])}
            />
          </Section>

          <Section title={`Users (${overview.users.length})`}>
            <Table
              headers={["email", "orgs", "agents", "sessions", "usage"]}
              rows={overview.users.map((user) => [
                <span>
                  {user.email}
                  <div className="text-xs text-muted-foreground">{user.display_name ?? user.user_id}</div>
                </span>,
                user.organization_count,
                user.agent_count,
                user.session_count,
                formatUsd(user.total_cost_usd),
              ])}
            />
          </Section>

          <Section title={`Agents (${overview.agents.length})`}>
            <Table
              headers={["agent", "organization", "sessions", "usage"]}
              rows={overview.agents.map((agent) => [
                <span>
                  {agent.name}
                  <div className="font-mono text-xs text-muted-foreground">{agent.id}</div>
                </span>,
                agent.organization_name,
                agent.session_count,
                formatUsd(agent.total_cost_usd),
              ])}
            />
          </Section>
        </div>
      )}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

function Table({ headers, rows }: { headers: string[]; rows: ReactNode[][] }) {
  if (rows.length === 0) {
    return <div className="text-sm text-muted-foreground">No rows.</div>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-border text-xs uppercase tracking-widest text-muted-foreground">
          <tr>{headers.map((header) => <th key={header} className="py-2 pr-4 font-medium">{header}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-border">
          {rows.map((row, i) => (
            <tr key={i}>{row.map((cell, j) => <td key={j} className="py-3 pr-4 align-top">{cell}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function formatUsd(value: string): string {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return `$${value}`;
  return parsed.toLocaleString(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 4 });
}
