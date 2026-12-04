import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { LINK_KEY_PROVIDERS } from "@mupt-ai/dari-gateway/link/key_providers";
import { type LinkStore, type LinkUsers, linkPlatform } from "@mupt-ai/dari-gateway/link/service";
import type { LinkPlatform } from "@mupt-ai/dari-gateway/platform/platform";
import { supabaseJwtVerifier } from "../auth/supabase_jwt";
import { credentialCipher } from "../credentials/cipher";
import { sharedRoutingDb } from "../db/client";
import { captureLinkEvent } from "../observability/posthog";
import { linkStore } from "../store/link";
import { linkUserStore } from "../store/link_users";
import { linkDeviceKinds, linkRelay } from "../relay/client";
import { hostedLinkPhone } from "./hosted_link_phone";

/**
 * Dari Link's storage on hosted Dari: the control plane's Postgres, through
 * the routing service's own role (store/link.ts). A database failure other
 * than a busy pool reads as the failed Link request it was before.
 */
export const hostedLinkStore: LinkStore = storageFailuresAreLinkFailures(linkStore(sharedRoutingDb));

// Each is built on first use, so a deployment without its config fails the
// request that needs it, and the KMS decrypt cache and JWKS are shared.
const cipher = once(() => credentialCipher());
const verifyJwt = once(() => supabaseJwtVerifier());

// Link's users on hosted Dari: Dari accounts and their plans, in the same database (store/link_users.ts).
const hostedLinkUserStore = storageFailuresAreLinkFailures(linkUserStore({
  db: sharedRoutingDb,
  cipher,
  verifyJwt,
  fetch: (url, init) => fetch(url, init),
  relay: () => linkRelay(),
  deviceKinds: () => linkDeviceKinds(),
  publicUrl: routingPublicUrl,
}));

function storageFailuresAreLinkFailures<T extends object>(store: T): T {
  return Object.fromEntries(
    Object.entries(store).map(([name, method]) => [
      name,
      async (...args: unknown[]) => {
        try {
          return await (method as (...args: unknown[]) => unknown)(...args);
        } catch (error) {
          if (error instanceof HttpError) throw error;
          console.error(`Dari Link ${name} failed:`, error);
          throw malformed();
        }
      },
    ]),
  ) as T;
}

// The routing service's public base URL, which a paired computer calls.
function routingPublicUrl(): string {
  const url = process.env.DARI_ROUTING_PUBLIC_URL?.trim().replace(/\/+$/, "");
  if (!url) throw new HttpError(503, "Dari Link devices are not configured on this deployment.", "link_not_configured");
  return url;
}

// The Dari web app, where Link users sign in and out.
function webAppUrl(): string {
  const app = process.env.DARI_WEB_APP_URL?.trim().replace(/\/+$/, "");
  if (!app) throw new HttpError(503, "Dari Link is not configured on this deployment.", "link_not_configured");
  return app;
}

/**
 * Link's users on hosted Dari: Dari accounts. A user signs in with Dari (the
 * app's `/link/sign-in` page) or by a code texted to their phone on the page
 * itself, so their plans are the ones their account already has, and the
 * pages' cookie remembers them.
 */
export const hostedLinkUsers: LinkUsers = {
  // An app belongs to the organization whose key registers it.
  openRegistration: false,
  sessionSecret() {
    const secret = process.env.DARI_LINK_SESSION_SECRET?.trim();
    if (!secret) throw new HttpError(503, "Dari Link is not configured on this deployment.", "link_not_configured");
    return secret;
  },
  signIn: {
    url: () => `${webAppUrl()}/link/sign-in`,
    signOutUrl: () => `${webAppUrl()}/link/sign-out`,
    redeem: hostedLinkUserStore.redeemSignIn,
    phone: hostedLinkPhone(),
  },
  keyProviders: LINK_KEY_PROVIDERS,
  registerApp: hostedLinkUserStore.registerApp,
  manager: hostedLinkUserStore.manager,
  // Requests are recorded from several instances after they finish, so the
  // hosted platform cannot say when its counts are complete.
  completeThrough: () => null,
  plans: hostedLinkUserStore.plans,
  plansWithIds: hostedLinkUserStore.plansWithIds,
  addKey: hostedLinkUserStore.addKey,
  // Plans connect on users' own computers; Dari holds none.
  connectable: linkDeviceKinds(),
  startConnect: hostedLinkUserStore.startConnect,
  completeConnect: hostedLinkUserStore.completeConnect,
  removePlan: hostedLinkUserStore.removePlan,
  devices: hostedLinkUserStore.devices,
  pairDevice: hostedLinkUserStore.pairDevice,
  removeDevice: hostedLinkUserStore.removeDevice,
  renameDevice: hostedLinkUserStore.renameDevice,
  track: captureLinkEvent,
};

/** Dari Link on hosted Dari: the gateway's rules over the control plane's storage. */
export const hostedLink: LinkPlatform = linkPlatform(hostedLinkStore, hostedLinkUsers);

function once<T>(make: () => T): () => T {
  let made: { value: T } | undefined;
  return () => (made ??= { value: make() }).value;
}

function malformed(): HttpError {
  return new HttpError(502, "Dari Link request failed.", "link_backend_failed");
}
