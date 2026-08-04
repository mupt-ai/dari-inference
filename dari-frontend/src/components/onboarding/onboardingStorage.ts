function onboardingStorageKey(organizationId: string): string {
  return `dari.onboardingDismissed.${organizationId}`;
}

export function isOnboardingDismissed(organizationId: string): boolean {
  try {
    return (
      window.localStorage.getItem(onboardingStorageKey(organizationId)) === "1"
    );
  } catch {
    return false;
  }
}

export function markOnboardingDismissed(organizationId: string): void {
  try {
    window.localStorage.setItem(onboardingStorageKey(organizationId), "1");
  } catch {
    // Ignore storage failures (private mode); the wizard just reopens next visit.
  }
}
