import type { OrganizationMember } from "@/lib/auth";

export type MemberLoadState =
  | { status: "loading" }
  | { status: "ready"; members: OrganizationMember[] }
  | { status: "failed" };

export function formatMemberName(
  member: Pick<OrganizationMember, "display_name" | "email" | "phone">
): string {
  return member.display_name?.trim() || member.email || member.phone || "";
}

export function formatApiKeyAttribution(
  attributedUserId: string | null,
  memberLoadState: MemberLoadState
): string {
  if (!attributedUserId) return "—";
  if (memberLoadState.status === "loading") return "Loading…";
  if (memberLoadState.status === "failed") return "Unavailable";

  const member = memberLoadState.members.find(
    (candidate) => candidate.user_id === attributedUserId
  );
  return member ? formatMemberName(member) : "Unavailable";
}
