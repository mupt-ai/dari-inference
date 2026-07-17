export function organizationMemberListErrorMessage(error: unknown): string {
  switch (getApiErrorStatus(error)) {
    case 401:
      return "Your session expired. Sign in again to view organization members.";
    case 403:
      return "You don't have permission to view this organization's members.";
    case 404:
      return "This organization is no longer available.";
    default:
      return "We couldn't load organization members. Check your connection and try again.";
  }
}

function getApiErrorStatus(error: unknown): number | null {
  if (!(error instanceof Error)) return null;
  const status = (error as Error & { status?: unknown }).status;
  return typeof status === "number" ? status : null;
}

export function organizationRoleUpdateErrorMessage(error: unknown): string {
  switch (getApiErrorStatus(error)) {
    case 401:
      return "Your session expired. Sign in again to change member roles.";
    case 403:
      return "You don't have permission to change this member's role.";
    case 404:
      return "This organization or member is no longer available.";
    case 409:
      return "This role change is no longer allowed. Review the latest roles and try again.";
    default:
      return "We couldn't change this member's role. Check your connection and try again.";
  }
}
