import { ModelsRoutingActivity } from "@/routes/observability/ModelsRoutingActivity";
import { ConversationsView } from "@/routes/observability/ConversationsView";
import { useActivityOutletContext } from "@/routes/observability/ActivityLayout";
import { PullRequestsView } from "@/routes/observability/PullRequestsView";
import { PeopleKeysView } from "@/routes/observability/PeopleKeysView";
import { ToolsView } from "@/routes/observability/ToolsView";
import type { ActivityViewId } from "@/routes/observability/activityViews";

export type ActivitySection = Exclude<ActivityViewId, "overview">;

export default function ActivitySectionPage({
  section,
}: {
  section: ActivitySection;
}) {
  const {
    organizationId,
    filters,
    timeRange,
    filterOptions,
    refreshVersion,
    trackActivityRequest,
  } = useActivityOutletContext();

  switch (section) {
    case "people":
      return (
        <PeopleKeysView
          organizationId={organizationId}
          filters={filters}
          peopleOptions={filterOptions.people}
          timeRange={timeRange}
          refreshVersion={refreshVersion}
          trackActivityRequest={trackActivityRequest}
        />
      );
    case "conversations":
      return (
        <ConversationsView
          organizationId={organizationId}
          filters={filters}
          timeRange={timeRange}
          refreshVersion={refreshVersion}
          trackActivityRequest={trackActivityRequest}
        />
      );
    case "pull-requests":
      return <PullRequestsView organizationId={organizationId} refreshVersion={refreshVersion} />;
    case "routing":
      return (
        <ModelsRoutingActivity
          organizationId={organizationId}
          filters={filters}
          timeRange={timeRange}
          refreshVersion={refreshVersion}
          trackActivityRequest={trackActivityRequest}
        />
      );
    case "tools":
    case "skills":
      return (
        <ToolsView
          key={section}
          organizationId={organizationId}
          filters={filters}
          timeRange={timeRange}
          mode={section}
          refreshVersion={refreshVersion}
          trackActivityRequest={trackActivityRequest}
        />
      );
  }
}
