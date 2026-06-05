import { MoreVertical } from "lucide-react";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { formatDate } from "@/lib/dates";
import type { RoutingApiKey } from "@/lib/auth";

type Props = {
  keys: RoutingApiKey[];
  onRevoke: (key: RoutingApiKey) => void;
};

export default function ApiKeyGrid({ keys, onRevoke }: Props) {
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
      {keys.map((key) => (
        <Card key={key.id}>
          <CardHeader className="flex flex-row items-start justify-between gap-2 space-y-0">
            <div className="flex flex-col gap-1.5">
              <CardTitle>{key.label}</CardTitle>
              <CardDescription>
                created {formatDate(key.created_at)}
              </CardDescription>
            </div>
            <DropdownMenu>
              <DropdownMenuTrigger
                aria-label="API key actions"
                className="-mr-1 -mt-1 inline-flex h-7 w-7 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <MoreVertical className="h-4 w-4" />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem
                  onSelect={() => onRevoke(key)}
                  className="text-destructive-foreground focus:bg-destructive/10 focus:text-destructive-foreground"
                >
                  Revoke
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </CardHeader>
          <CardContent className="flex flex-col gap-1 text-xs text-muted-foreground">
            <div>
              <span className="uppercase tracking-widest">prefix</span>{" "}
              <code className="text-foreground">{key.key_prefix}...</code>
            </div>
            <div>
              <span className="uppercase tracking-widest">last used</span>{" "}
              <span className="text-foreground">
                {key.last_used_at ? formatDate(key.last_used_at) : "never"}
              </span>
            </div>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
