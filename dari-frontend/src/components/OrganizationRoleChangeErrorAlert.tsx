import { CircleAlert, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

type OrganizationRoleChangeErrorAlertProps = {
  memberLabel: string;
  message: string;
  onDismiss: () => void;
};

export function OrganizationRoleChangeErrorAlert({
  memberLabel,
  message,
  onDismiss,
}: OrganizationRoleChangeErrorAlertProps) {
  return (
    <Card
      role="alert"
      aria-atomic="true"
      className="fixed bottom-[max(1rem,env(safe-area-inset-bottom))] left-[max(1rem,env(safe-area-inset-left))] right-[max(1rem,env(safe-area-inset-right))] z-40 border-destructive/50 bg-card shadow-lg sm:left-auto sm:w-96"
    >
      <div className="flex items-start gap-3 p-4 pr-2">
        <CircleAlert
          className="mt-0.5 size-5 shrink-0 text-destructive"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">
            Role Change Failed
          </p>
          <p className="mt-1 break-words text-pretty text-sm text-muted-foreground">
            Couldn’t change the role for {memberLabel}. {message}
          </p>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="min-h-11 min-w-11 shrink-0"
          aria-label="Dismiss Role Change Error"
          onClick={onDismiss}
        >
          <X className="size-4" aria-hidden="true" />
        </Button>
      </div>
    </Card>
  );
}
