import { toast } from "sonner";

const ROLE_CHANGE_ERROR_TOAST_ID = "organization-role-change-error";

type OrganizationRoleChangeErrorToastOptions = {
  memberLabel: string;
  message: string;
  onDismiss: () => void;
};

export function showOrganizationRoleChangeErrorToast({
  memberLabel,
  message,
  onDismiss,
}: OrganizationRoleChangeErrorToastOptions): void {
  toast.error("Role Change Failed", {
    id: ROLE_CHANGE_ERROR_TOAST_ID,
    description: `Couldn’t change the role for ${memberLabel}. ${message}`,
    duration: Infinity,
    closeButton: true,
    onDismiss,
  });
}

export function dismissOrganizationRoleChangeErrorToast(): void {
  toast.dismiss(ROLE_CHANGE_ERROR_TOAST_ID);
}
