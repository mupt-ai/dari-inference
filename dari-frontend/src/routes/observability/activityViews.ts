import {
  CHAT_ACTIVITY_SOURCE_PROTOCOLS,
  type RoutingActivitySourceProtocol,
} from "@/lib/routingActivitySources";

export type ActivitySourceSelection = "selectable" | "chat_only";

export const ACTIVITY_VIEWS = [
  {
    id: "overview",
    label: "Overview",
    to: "/activity",
    end: true,
    sourceSelection: "selectable",
  },
  {
    id: "people",
    label: "People & Keys",
    to: "/activity/people",
    end: false,
    sourceSelection: "chat_only",
  },
  {
    id: "conversations",
    label: "Conversations",
    to: "/activity/conversations",
    end: false,
    sourceSelection: "selectable",
  },
  {
    id: "routing",
    label: "Models & Routing",
    to: "/activity/routing",
    end: false,
    sourceSelection: "chat_only",
  },
  {
    id: "tools",
    label: "Tools",
    to: "/activity/tools",
    end: false,
    sourceSelection: "selectable",
  },
  {
    id: "skills",
    label: "Skills",
    to: "/activity/skills",
    end: false,
    sourceSelection: "selectable",
  },
] as const satisfies ReadonlyArray<{
  id: string;
  label: string;
  to: string;
  end: boolean;
  sourceSelection: ActivitySourceSelection;
}>;

export type ActivityViewId = (typeof ACTIVITY_VIEWS)[number]["id"];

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

export function activitySourceProtocolsForView(
  viewId: ActivityViewId,
  selectedProtocols: readonly RoutingActivitySourceProtocol[],
): RoutingActivitySourceProtocol[] {
  const view = ACTIVITY_VIEWS.find((candidate) => candidate.id === viewId);
  if (!view) {
    throw new Error(`Unsupported Activity view: ${viewId}`);
  }
  return view.sourceSelection === "chat_only"
    ? [...CHAT_ACTIVITY_SOURCE_PROTOCOLS]
    : [...selectedProtocols];
}
