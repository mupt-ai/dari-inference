import { Link } from "react-router-dom";

import { cn } from "@/lib/utils";

export type RouterSection = "routers" | "templates";

const TABS: Array<{ label: string; section: RouterSection; to: string }> = [
  { label: "Your Routers", section: "routers", to: "/routers" },
  { label: "Templates", section: "templates", to: "/routers/templates" },
];

export function RouterSectionTabs({
  activeSection,
}: {
  activeSection: RouterSection;
}) {
  return (
    <nav aria-label="Router Sections" className="mb-6 flex gap-6 border-b border-border">
      {TABS.map((tab) => {
        const active = tab.section === activeSection;
        return (
          <Link
            key={tab.section}
            to={tab.to}
            aria-current={active ? "page" : undefined}
            className={cn(
              "-mb-px border-b-2 px-1 pb-2 text-sm transition-colors",
              active
                ? "border-brand text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}
