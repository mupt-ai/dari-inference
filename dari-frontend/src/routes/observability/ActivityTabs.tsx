import { NavLink, useSearchParams } from "react-router-dom";

import { cn } from "@/lib/utils";
import { activityFilterSearchFromParams } from "@/routes/observability/activityFilterState";

const ACTIVITY_TABS = [
  { label: "Overview", to: "/activity", end: true },
  { label: "People & Keys", to: "/activity/people", end: false },
  {
    label: "Conversations",
    to: "/activity/conversations",
    end: false,
  },
  { label: "Models & Routing", to: "/activity/routing", end: false },
  { label: "Tools", to: "/activity/tools", end: false },
  { label: "Skills", to: "/activity/skills", end: false },
] as const;

export function ActivityTabs({ className }: { className?: string }) {
  const [searchParams] = useSearchParams();
  const filterSearch = activityFilterSearchFromParams(searchParams);

  return (
    <nav
      className={cn(
        "flex gap-5 overflow-x-auto border-b border-border [scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
        className,
      )}
      aria-label="Activity Views"
    >
      {ACTIVITY_TABS.map((tab) => (
        <NavLink
          key={tab.to}
          to={`${tab.to}${filterSearch ? `?${filterSearch}` : ""}`}
          end={tab.end}
          className={({ isActive }) =>
            cn(
              "-mb-px inline-flex h-10 shrink-0 items-center border-b px-0.5 text-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
              isActive
                ? "border-brand text-brand"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )
          }
        >
          {tab.label}
        </NavLink>
      ))}
    </nav>
  );
}
