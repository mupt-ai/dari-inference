import { ChevronDown, LoaderCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { OrganizationMember, OrganizationRole } from "@/lib/auth";
import {
  formatOrganizationRole,
  getOrganizationRoleChangePolicy,
  isOrganizationRole,
} from "@/lib/organizationRoles";

type OrganizationMemberRoleSelectProps = {
  id: string;
  actorUserId: string;
  actorRole: OrganizationRole;
  member: OrganizationMember;
  ownerCount: number;
  disabled: boolean;
  updating: boolean;
  describedBy?: string;
  onRoleChange: (role: OrganizationRole) => void;
};

export function OrganizationMemberRoleSelect({
  id,
  actorUserId,
  actorRole,
  member,
  ownerCount,
  disabled,
  updating,
  describedBy,
  onRoleChange,
}: OrganizationMemberRoleSelectProps) {
  const policy = getOrganizationRoleChangePolicy({
    actorUserId,
    actorRole,
    member,
    ownerCount,
  });
  if (policy === null) {
    return <span>{formatOrganizationRole(member.role)}</span>;
  }

  const memberName = member.display_name || member.email;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          id={id}
          type="button"
          variant="ghost"
          size="sm"
          disabled={disabled}
          aria-label={`Change ${memberName}’s role, currently ${formatOrganizationRole(member.role)}`}
          aria-describedby={describedBy}
          aria-busy={updating}
          className="-ml-2 min-w-28 justify-between gap-2 px-2 text-sm font-normal text-muted-foreground disabled:opacity-100"
        >
          {formatOrganizationRole(member.role)}
          {updating ? (
            <LoaderCircle
              className="size-3.5 animate-spin opacity-60"
              aria-hidden="true"
            />
          ) : (
            <ChevronDown className="size-3.5 opacity-60" aria-hidden="true" />
          )}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className={policy.helperText ? "w-72" : "min-w-32"}
      >
        <DropdownMenuRadioGroup
          value={member.role}
          onValueChange={(value) => {
            if (isOrganizationRole(value)) onRoleChange(value);
          }}
        >
          {policy.options.map((option) => (
            <DropdownMenuRadioItem
              key={option.role}
              value={option.role}
              disabled={option.disabled}
            >
              {formatOrganizationRole(option.role)}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        {policy.helperText ? (
          <p className="mt-1 border-t border-border px-2 py-2 text-pretty text-xs text-muted-foreground">
            {policy.helperText}
          </p>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
