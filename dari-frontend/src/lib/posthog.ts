import { POSTHOG_HOST, POSTHOG_KEY } from "@/lib/env";
import type { BootstrappedUser, Organization } from "@/lib/auth";

type PostHogClient = typeof import("posthog-js").default;
type PendingIdentity = {
  user: BootstrappedUser;
  organization: Organization;
};

let posthogClient: PostHogClient | null = null;
let initStarted = false;
let lastCapturedUrl: string | null = null;
let pendingIdentity: PendingIdentity | null = null;

/**
 * Start analytics and session replay for one of the bundles over these
 * sources: `app` (app.dari.dev) or `console` (the Dari Link developer
 * console). Every event and replay carries it as `surface`.
 */
export function initPostHog(surface: "app" | "console" | "link"): void {
  if (initStarted || !POSTHOG_KEY) return;
  initStarted = true;

  void import("posthog-js").then(({ default: posthog }) => {
    posthog.init(POSTHOG_KEY, {
      api_host: POSTHOG_HOST,
      autocapture: true,
      capture_pageview: false,
      capture_pageleave: true,
      disable_session_recording: false,
      mask_personal_data_properties: true,
      session_recording: {
        maskAllInputs: true,
      },
    });

    posthog.register({ surface });
    posthogClient = posthog;
    if (pendingIdentity) {
      applyIdentity(posthog, pendingIdentity);
    }
    capturePostHogPageView();
  });
}

export function capturePostHogPageView(): void {
  if (!posthogClient) return;

  const currentUrl = window.location.href;
  if (currentUrl === lastCapturedUrl) return;

  lastCapturedUrl = currentUrl;
  posthogClient.capture("$pageview", { $current_url: currentUrl });
}

export function identifyPostHogUser(
  user: BootstrappedUser,
  organization: Organization
): void {
  pendingIdentity = { user, organization };
  if (posthogClient) {
    applyIdentity(posthogClient, pendingIdentity);
  }
}

export function resetPostHog(): void {
  pendingIdentity = null;
  lastCapturedUrl = null;
  posthogClient?.reset();
}

function applyIdentity(
  client: PostHogClient,
  { user, organization }: PendingIdentity
): void {
  client.identify(user.user_id, {
    email: user.email,
    name: user.display_name ?? undefined,
    is_admin: user.is_admin,
  });
  client.group("organization", organization.id, {
    name: organization.name,
    slug: organization.slug,
    role: organization.role,
    is_personal: organization.is_personal,
  });
}
