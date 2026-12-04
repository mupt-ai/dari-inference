import { NavLink, useSearchParams } from "react-router-dom";

import { cn } from "@/lib/utils";
import {
  activityFilterSearchParams,
  activityFiltersFromSearchParams,
} from "@/routes/observability/activityFilterState";
import { ACTIVITY_VIEWS } from "@/routes/observability/activityViews";

export function ActivityTabs({
  className,
  views = ACTIVITY_VIEWS,
}: {
  className?: string;
  views?: ReadonlyArray<(typeof ACTIVITY_VIEWS)[number]>;
}) {
  const [searchParams] = useSearchParams();
  const filters = activityFiltersFromSearchParams(searchParams);

  return (
    <nav
      className={cn(
        "flex gap-5 overflow-x-auto border-b border-border [scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
        className,
      )}
      aria-label="Activity Views"
    >
      {views.map((tab) => {
        const filterSearch = activityFilterSearchParams(filters).toString();
        return (
          <NavLink
            key={tab.to}
            to={`${tab.to}${filterSearch ? `?${filterSearch}` : ""}`}
            end={tab.end}
            className={({ isActive }) =>
              cn(
                "-mb-px inline-flex h-10 shrink-0 items-center border-b-2 px-0.5 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                isActive
                  ? "border-brand font-medium text-foreground"
                  : "border-transparent text-muted-foreground hover:text-foreground",
              )
            }
          >
            {tab.label}
          </NavLink>
        );
      })}
    </nav>
  );
}
