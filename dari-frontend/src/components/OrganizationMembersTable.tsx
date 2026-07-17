import { useMemo, useState, type ReactNode } from "react";
import { ChevronsUpDown, Search } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { OrganizationMember } from "@/lib/auth";
import {
  DEFAULT_ORGANIZATION_MEMBER_SORT,
  filterAndSortOrganizationMembers,
  nextOrganizationMemberSort,
  paginateOrganizationMembers,
  type OrganizationMemberSort,
  type OrganizationMemberSortColumn,
} from "@/lib/organizationMemberList";
import { cn, formatDate } from "@/lib/utils";

type OrganizationMembersTableProps = {
  members: readonly OrganizationMember[];
  actorUserId: string;
  renderRoleCell: (member: OrganizationMember) => ReactNode;
};

type SortHeaderProps = {
  column: OrganizationMemberSortColumn;
  label: string;
  sort: OrganizationMemberSort;
  className?: string;
  onSort: (column: OrganizationMemberSortColumn) => void;
};

export function OrganizationMembersTable({
  members,
  actorUserId,
  renderRoleCell,
}: OrganizationMembersTableProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [sort, setSort] = useState<OrganizationMemberSort>(
    DEFAULT_ORGANIZATION_MEMBER_SORT
  );
  const [requestedPage, setRequestedPage] = useState(1);

  const visibleMembers = useMemo(
    () => filterAndSortOrganizationMembers(members, searchQuery, sort),
    [members, searchQuery, sort]
  );
  const page = paginateOrganizationMembers(visibleMembers, requestedPage);

  const handleSort = (column: OrganizationMemberSortColumn) => {
    setSort((current) => nextOrganizationMemberSort(current, column));
    setRequestedPage(1);
  };

  return (
    <div>
      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
        <div className="w-full max-w-sm">
          <label
            htmlFor="organization-member-search"
            className="mb-1.5 block text-xs text-muted-foreground"
          >
            Search Members
          </label>
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
              aria-hidden="true"
            />
            <Input
              id="organization-member-search"
              type="search"
              value={searchQuery}
              onChange={(event) => {
                setSearchQuery(event.target.value);
                setRequestedPage(1);
              }}
              placeholder="Search by name or email…"
              aria-controls="organization-members-table"
              className="min-h-11 pl-9"
            />
          </div>
        </div>
        <p
          className="whitespace-nowrap text-xs tabular-nums text-muted-foreground"
          aria-live="polite"
        >
          {visibleMembers.length} of {members.length}{" "}
          {members.length === 1 ? "Member" : "Members"}
        </p>
      </div>

      <div className="overflow-x-auto border border-border">
        <table
          id="organization-members-table"
          className="w-full min-w-[36rem] table-fixed text-sm"
        >
          <colgroup>
            <col className="w-3/5" />
            <col className="w-1/5" />
            <col className="w-1/5" />
          </colgroup>
          <thead className="border-b border-border bg-muted/30 text-left text-xs uppercase tracking-widest text-muted-foreground">
            <tr>
              <SortHeader
                column="name"
                label="User"
                sort={sort}
                onSort={handleSort}
              />
              <SortHeader
                column="role"
                label="Role"
                sort={sort}
                onSort={handleSort}
              />
              <SortHeader
                column="joined"
                label="Joined"
                sort={sort}
                className="whitespace-nowrap"
                onSort={handleSort}
              />
            </tr>
          </thead>
          <tbody>
            {page.items.length === 0 ? (
              <tr>
                <td colSpan={3} className="px-3 py-8 text-center">
                  <p className="text-sm text-foreground">No Members Found</p>
                  <p className="mt-1 text-pretty text-xs text-muted-foreground">
                    Try another name or email address.
                  </p>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="mt-3 min-h-11"
                    onClick={() => setSearchQuery("")}
                  >
                    Clear Search
                  </Button>
                </td>
              </tr>
            ) : (
              page.items.map((member) => (
                <tr
                  key={member.user_id}
                  className="border-b border-border last:border-b-0"
                >
                  <td className="min-w-0 px-3 py-2">
                    <div className="max-w-3xl">
                      <div className="break-words font-medium text-foreground">
                        {member.display_name || member.email}
                        {member.user_id === actorUserId ? (
                          <span className="ml-1 font-normal text-muted-foreground">
                            (You)
                          </span>
                        ) : null}
                      </div>
                      {member.display_name ? (
                        <div className="break-words text-xs text-muted-foreground">
                          {member.email}
                        </div>
                      ) : null}
                    </div>
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {renderRoleCell(member)}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 tabular-nums text-muted-foreground">
                    {formatDate(member.created_at)}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {visibleMembers.length > 0 ? (
        <div className="grid gap-3 border border-t-0 border-border px-3 py-2 text-xs text-muted-foreground sm:grid-cols-[1fr_auto_1fr] sm:items-center">
          <p className="tabular-nums">
            Showing {page.rangeStart}–{page.rangeEnd} of {visibleMembers.length}
          </p>
          {page.pageCount > 1 ? (
            <nav
              aria-label="Members Pagination"
              className="flex items-center gap-3 sm:col-start-2"
            >
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="min-h-11"
                disabled={page.page === 1}
                onClick={() => setRequestedPage(page.page - 1)}
              >
                Previous
              </Button>
              <span className="whitespace-nowrap tabular-nums text-foreground">
                Page {page.page} of {page.pageCount}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="min-h-11"
                disabled={page.page === page.pageCount}
                onClick={() => setRequestedPage(page.page + 1)}
              >
                Next
              </Button>
            </nav>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function SortHeader({
  column,
  label,
  sort,
  className,
  onSort,
}: SortHeaderProps) {
  const active = sort.column === column;
  const nextSort = nextOrganizationMemberSort(sort, column);
  const ariaSort = active
    ? sort.direction === "asc"
      ? "ascending"
      : "descending"
    : "none";

  return (
    <th scope="col" aria-sort={ariaSort} className={className}>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="min-h-11 w-full justify-start gap-1 px-3 py-2 text-xs font-normal text-muted-foreground hover:text-foreground"
        aria-label={`Sort Members by ${label}, ${nextSort.direction === "asc" ? "ascending" : "descending"}`}
        onClick={() => onSort(column)}
      >
        {label}
        <ChevronsUpDown
          className={cn(
            "size-3.5 opacity-50",
            active && "opacity-100",
            active &&
              sort.direction === "asc" &&
              "[&>path:first-child]:stroke-muted-foreground/30 [&>path:last-child]:stroke-brand",
            active &&
              sort.direction === "desc" &&
              "[&>path:first-child]:stroke-brand [&>path:last-child]:stroke-muted-foreground/30"
          )}
          aria-hidden="true"
        />
      </Button>
    </th>
  );
}
