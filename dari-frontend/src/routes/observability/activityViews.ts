export const ACTIVITY_VIEWS = [
  {
    id: "overview",
    label: "Overview",
    to: "/activity",
    end: true,
  },
  {
    id: "people",
    label: "People & Keys",
    to: "/activity/people",
    end: false,
  },
  {
    id: "conversations",
    label: "Agent Sessions",
    to: "/activity/conversations",
    end: false,
  },
  {
    id: "pull-requests",
    label: "Pull Requests",
    to: "/activity/pull-requests",
    end: false,
  },
  {
    id: "routing",
    label: "Models & Routing",
    to: "/activity/routing",
    end: false,
  },
  {
    id: "tools",
    label: "Tools",
    to: "/activity/tools",
    end: false,
  },
  {
    id: "skills",
    label: "Skills",
    to: "/activity/skills",
    end: false,
  },
] as const satisfies ReadonlyArray<{
  id: string;
  label: string;
  to: string;
  end: boolean;
}>;

export type ActivityViewId = (typeof ACTIVITY_VIEWS)[number]["id"];

/** Where a member's Activity lives: their own agent sessions. */
export const MEMBER_ACTIVITY_PATH = "/activity/conversations";

/** The views a role sees: all of them, or a member's own agent sessions. */
export function activityViewsFor(canViewOrganization: boolean) {
  return canViewOrganization
    ? ACTIVITY_VIEWS
    : ACTIVITY_VIEWS.filter((view) => view.to === MEMBER_ACTIVITY_PATH);
}

export function activityViewForPath(pathname: string) {
  const normalizedPath = pathname.replace(/\/+$/, "") || "/";
  const view = ACTIVITY_VIEWS.find((candidate) =>
    candidate.end
      ? normalizedPath === candidate.to
      : normalizedPath === candidate.to ||
        normalizedPath.startsWith(`${candidate.to}/`),
  );
  if (!view) {
    throw new Error(`Unsupported Activity path: ${pathname}`);
  }
  return view;
}
