import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  grantAdminUserAccess,
  revokeAdminUserAccess,
  searchAdminAccessUsers,
  type AdminAccessStatusFilter,
  type AdminAccessUser,
} from "@/lib/admin";
import { formatDateTime } from "@/lib/utils";

type Props = {
  onInfo: (message: string | null) => void;
  onError: (message: string | null) => void;
};

type AccessAction = "grant" | "revoke";

type BusyUser = {
  id: string;
  action: AccessAction;
};

export function AdminAccessSection({ onInfo, onError }: Props) {
  const [query, setQuery] = useState("");
  const [accessStatus, setAccessStatus] =
    useState<AdminAccessStatusFilter>("pending");
  const [users, setUsers] = useState<AdminAccessUser[]>([]);
  const [searching, setSearching] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const [busyUser, setBusyUser] = useState<BusyUser | null>(null);

  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2) {
      setUsers([]);
      setHasSearched(false);
      setSearching(false);
      return;
    }

    let cancelled = false;
    const timer = window.setTimeout(() => {
      setSearching(true);
      setHasSearched(true);
      searchAdminAccessUsers(trimmed, { accessStatus })
        .then((next) => {
          if (!cancelled) setUsers(next);
        })
        .catch((e) => {
          if (!cancelled) onError(e instanceof Error ? e.message : String(e));
        })
        .finally(() => {
          if (!cancelled) setSearching(false);
        });
    }, 250);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [accessStatus, onError, query]);

  const applyUpdatedUser = (updated: AdminAccessUser) => {
    setUsers((current) => {
      const remaining = current.filter((user) => user.user_id !== updated.user_id);
      if (!matchesStatusFilter(updated, accessStatus)) return remaining;
      return [updated, ...remaining];
    });
  };

  const grantAccess = async (user: AdminAccessUser) => {
    onError(null);
    onInfo(null);
    setBusyUser({ id: user.user_id, action: "grant" });
    try {
      const granted = await grantAdminUserAccess(user.user_id);
      applyUpdatedUser(granted);
      onInfo(`Granted access to ${user.email}.`);
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyUser(null);
    }
  };

  const revokeAccess = async (user: AdminAccessUser) => {
    onError(null);
    onInfo(null);
    setBusyUser({ id: user.user_id, action: "revoke" });
    try {
      const revoked = await revokeAdminUserAccess(user.user_id);
      applyUpdatedUser(revoked);
      onInfo(`Revoked access for ${user.email}.`);
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyUser(null);
    }
  };

  return (
    <Card className="mb-6">
      <CardHeader>
        <CardTitle className="text-base">User access</CardTitle>
        <p className="mt-1 text-sm text-muted-foreground">
          Search by email, name, or user id before granting or revoking app access.
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search users by email, name, or id"
            className="sm:max-w-md"
          />
          <label className="flex shrink-0 items-center gap-2 text-sm text-muted-foreground">
            <span>Status</span>
            <select
              value={accessStatus}
              onChange={(event) =>
                setAccessStatus(event.target.value as AdminAccessStatusFilter)
              }
              className="h-9 border border-border bg-background px-2 text-foreground"
            >
              <option value="pending">Pending</option>
              <option value="approved">Approved</option>
              <option value="all">All</option>
            </select>
          </label>
        </div>

        {searching ? (
          <div className="space-y-2">
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </div>
        ) : query.trim().length < 2 ? (
          <EmptyAccessState>
            Type at least 2 characters to search. The page never loads the full
            waitlist.
          </EmptyAccessState>
        ) : users.length === 0 ? (
          <EmptyAccessState>
            {hasSearched ? "No matching users." : "Searching…"}
          </EmptyAccessState>
        ) : (
          <AccessUsersTable
            users={users}
            busyUser={busyUser}
            onGrant={grantAccess}
            onRevoke={revokeAccess}
          />
        )}
      </CardContent>
    </Card>
  );
}

function AccessUsersTable({
  users,
  busyUser,
  onGrant,
  onRevoke,
}: {
  users: AdminAccessUser[];
  busyUser: BusyUser | null;
  onGrant: (user: AdminAccessUser) => void;
  onRevoke: (user: AdminAccessUser) => void;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-border text-xs uppercase tracking-widest text-muted-foreground">
          <tr>
            <th className="py-2 pr-4 font-medium">User</th>
            <th className="py-2 pr-4 font-medium">Status</th>
            <th className="py-2 pr-4 font-medium">Created</th>
            <th className="py-2 text-right font-medium">Action</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {users.map((user) => {
            const action = user.access_status === "approved" ? "revoke" : "grant";
            const busy =
              busyUser?.id === user.user_id && busyUser.action === action;
            return (
              <tr key={user.user_id}>
                <td className="py-3 pr-4 align-middle">
                  <div className="min-w-0">
                    <div className="truncate">{user.display_name ?? user.email}</div>
                    {user.display_name ? (
                      <div className="truncate text-xs text-muted-foreground">
                        {user.email}
                      </div>
                    ) : null}
                    <div className="truncate font-mono text-[11px] text-muted-foreground/70">
                      {user.user_id}
                    </div>
                  </div>
                </td>
                <td className="py-3 pr-4 align-middle">
                  <AccessStatusBadge status={user.access_status} />
                </td>
                <td className="py-3 pr-4 align-middle text-xs text-muted-foreground">
                  {formatDateTime(user.created_at)}
                </td>
                <td className="py-3 text-right align-middle">
                  {action === "grant" ? (
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => onGrant(user)}
                      disabled={busy}
                    >
                      {busy ? "Granting…" : "Grant access"}
                    </Button>
                  ) : (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => onRevoke(user)}
                      disabled={busy}
                    >
                      {busy ? "Revoking…" : "Revoke access"}
                    </Button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function AccessStatusBadge({ status }: { status: AdminAccessUser["access_status"] }) {
  return (
    <span className="inline-flex border border-border px-2 py-0.5 text-xs capitalize text-muted-foreground">
      {status}
    </span>
  );
}

function EmptyAccessState({ children }: { children: string }) {
  return (
    <div className="border border-dashed border-border p-5 text-center text-sm text-muted-foreground">
      {children}
    </div>
  );
}

function matchesStatusFilter(
  user: AdminAccessUser,
  accessStatus: AdminAccessStatusFilter
): boolean {
  return accessStatus === "all" || user.access_status === accessStatus;
}
