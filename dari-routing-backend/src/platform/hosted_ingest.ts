import type { RoutingDb } from "../db/client";
import { objectStore } from "../storage/object_store";
import { recordRoutingUsage } from "../store/cost_events";
import {
  eligibleConversationTitleGeneration,
  recordConversationTitle,
  type ConversationTitleGeneration,
  type ConversationTitleTrigger,
} from "../store/conversation_titles";
import { recordGatewayDecision, recordPrivateRequest, recordRoutingRequest, type RoutingBlobs, type StoredRequest } from "../store/routing_requests";

type Env = Record<string, string | undefined>;

/** What the hosted platform records about each request it serves. */
export type RoutingIngest = {
  /** Bills one managed-key call; returns its cost event's ID. */
  recordUsage(payload: unknown): Promise<string>;
  /** Stores one request report; returns its row's ID and whether this call created it. */
  recordRequest(payload: unknown): Promise<StoredRequest>;
  /** Keeps only a private request's router fee; returns its cost event's ID, if it owes one. */
  recordPrivateRequest(payload: unknown): Promise<string | null>;
  /** Joins a connected gateway's routing decision to hosted's row of the request it handed hosted. */
  recordGatewayDecision(args: { organizationId: string; hostedRequestId: string; payload: unknown }): Promise<"stored" | "pending" | "dropped">;
  eligibleTitle(requestRecordId: string, trigger: ConversationTitleTrigger): Promise<ConversationTitleGeneration | null>;
  recordTitle(requestRecordId: string, title: string): Promise<boolean>;
};

/**
 * The control plane's Postgres, written over the routing service's own
 * pool, and its routing log bucket (`ROUTING_LOG_BUCKET` on the store
 * `OBJECT_STORE_BACKEND` names) for request content. Both are resolved on
 * first use, so a missing setting fails the write that needs it.
 */
export function routingIngestFromDb(db: () => RoutingDb, env: Env = process.env): RoutingIngest {
  const routingBlobs = routingBlobsFromEnv(env);
  return {
    recordUsage: (payload) => recordRoutingUsage(db(), payload),
    recordRequest: (payload) => recordRoutingRequest(db(), routingBlobs(), payload),
    recordPrivateRequest: (payload) => recordPrivateRequest(db(), payload),
    recordGatewayDecision: (args) => recordGatewayDecision(db(), routingBlobs(), args),
    eligibleTitle: (requestRecordId, trigger) => eligibleConversationTitleGeneration(db(), requestRecordId, trigger),
    recordTitle: (requestRecordId, title) => recordConversationTitle(db(), requestRecordId, title),
  };
}

/** The routing log bucket, opened on first use so a missing setting fails the write that needs it. */
export function routingBlobsFromEnv(env: Env = process.env): () => RoutingBlobs {
  let blobs: RoutingBlobs | undefined;
  return () => {
    if (blobs === undefined) {
      const bucket = env.ROUTING_LOG_BUCKET?.trim();
      if (!bucket) throw new Error("ROUTING_LOG_BUCKET is not configured.");
      blobs = { store: objectStore(env), bucket };
    }
    return blobs;
  };
}
