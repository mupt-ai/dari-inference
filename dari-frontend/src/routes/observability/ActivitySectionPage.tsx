import { ModelsRoutingActivity } from "@/routes/observability/ModelsRoutingActivity";
import { ConversationsView } from "@/routes/observability/ConversationsView";
import { useActivityOutletContext } from "@/routes/observability/ActivityLayout";
import { PeopleKeysView } from "@/routes/observability/PeopleKeysView";
import { ToolsView } from "@/routes/observability/ToolsView";

export type ActivitySection =
  | "people"
  | "conversations"
  | "routing"
  | "tools"
  | "skills";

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
  } = useActivityOutletContext();

  switch (section) {
    case "people":
      return (
        <PeopleKeysView
          organizationId={organizationId}
          filters={filters}
          peopleOptions={filterOptions.people}
          timeRange={timeRange}
        />
      );
    case "conversations":
      return (
        <ConversationsView
          organizationId={organizationId}
          filters={filters}
          timeRange={timeRange}
        />
      );
    case "routing":
      return (
        <ModelsRoutingActivity
          organizationId={organizationId}
          filters={filters}
          timeRange={timeRange}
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
        />
      );
  }
}
