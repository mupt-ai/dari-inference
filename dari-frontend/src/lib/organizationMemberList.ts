import type {
  OrganizationMember,
  OrganizationRole,
} from "@/lib/auth";

export const ORGANIZATION_MEMBERS_PAGE_SIZE = 20;

export type OrganizationMemberSortColumn = "name" | "role" | "joined";
export type OrganizationMemberSortDirection = "asc" | "desc";

export type OrganizationMemberSort = {
  column: OrganizationMemberSortColumn;
  direction: OrganizationMemberSortDirection;
};

export const DEFAULT_ORGANIZATION_MEMBER_SORT: OrganizationMemberSort = {
  column: "name",
  direction: "asc",
};

const ROLE_ORDER: Record<OrganizationRole, number> = {
  owner: 0,
  admin: 1,
  member: 2,
};

const DEFAULT_SORT_DIRECTIONS: Record<
  OrganizationMemberSortColumn,
  OrganizationMemberSortDirection
> = {
  name: "asc",
  role: "asc",
  joined: "desc",
};

const MEMBER_NAME_COLLATOR = new Intl.Collator("en", {
  sensitivity: "base",
  numeric: true,
});

export function nextOrganizationMemberSort(
  current: OrganizationMemberSort,
  column: OrganizationMemberSortColumn
): OrganizationMemberSort {
  if (current.column !== column) {
    return { column, direction: DEFAULT_SORT_DIRECTIONS[column] };
  }
  return {
    column,
    direction: current.direction === "asc" ? "desc" : "asc",
  };
}

export function filterAndSortOrganizationMembers(
  members: readonly OrganizationMember[],
  searchQuery: string,
  sort: OrganizationMemberSort
): OrganizationMember[] {
  const query = searchQuery.trim().toLocaleLowerCase();
  const filteredMembers = query
    ? members.filter((member) => memberMatchesQuery(member, query))
    : members;

  return [...filteredMembers].sort((left, right) =>
    compareOrganizationMembers(left, right, sort)
  );
}

export function paginateOrganizationMembers(
  members: readonly OrganizationMember[],
  requestedPage: number,
  pageSize = ORGANIZATION_MEMBERS_PAGE_SIZE
) {
  const pageCount = Math.max(1, Math.ceil(members.length / pageSize));
  const page = Math.min(Math.max(requestedPage, 1), pageCount);
  const startIndex = (page - 1) * pageSize;
  const items = members.slice(startIndex, startIndex + pageSize);

  return {
    items,
    page,
    pageCount,
    rangeStart: items.length === 0 ? 0 : startIndex + 1,
    rangeEnd: startIndex + items.length,
  };
}

function memberMatchesQuery(
  member: OrganizationMember,
  normalizedQuery: string
): boolean {
  return [member.display_name, member.email, member.phone].some((value) =>
    value?.toLocaleLowerCase().includes(normalizedQuery) ?? false
  );
}

function compareOrganizationMembers(
  left: OrganizationMember,
  right: OrganizationMember,
  sort: OrganizationMemberSort
): number {
  let comparison: number;
  switch (sort.column) {
    case "name":
      comparison = compareMemberNames(left, right);
      break;
    case "role":
      comparison = ROLE_ORDER[left.role] - ROLE_ORDER[right.role];
      break;
    case "joined":
      comparison = Date.parse(left.created_at) - Date.parse(right.created_at);
      break;
  }

  if (comparison !== 0) {
    return sort.direction === "asc" ? comparison : -comparison;
  }

  const nameComparison = compareMemberNames(left, right);
  if (nameComparison !== 0) return nameComparison;
  return MEMBER_NAME_COLLATOR.compare(left.user_id, right.user_id);
}

function compareMemberNames(
  left: OrganizationMember,
  right: OrganizationMember
): number {
  const leftName = left.display_name?.trim() || left.email || left.phone || "";
  const rightName = right.display_name?.trim() || right.email || right.phone || "";
  return MEMBER_NAME_COLLATOR.compare(leftName, rightName);
}
