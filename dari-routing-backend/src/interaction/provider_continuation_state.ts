import {
  decodeUntrustedProviderContinuationState as coreDecode,
  encodeProviderContinuationState as coreEncode,
  providerIdentityFromModel as coreProviderIdentityFromModel,
  type ProviderContinuationState,
  type ProviderIdentity,
} from "@dari/router-core";

import { rethrowFrameworkErrorAsHttp } from "../http/errors";

export type { ProviderContinuationState, ProviderIdentity } from "@dari/router-core";
export { compatibleProviderContinuation, sameProviderIdentity } from "@dari/router-core";

export function encodeProviderContinuationState(value: ProviderContinuationState): string {
  try {
    return coreEncode(value);
  } catch (error) {
    rethrowFrameworkErrorAsHttp(error, 500);
  }
}

export function decodeUntrustedProviderContinuationState(value: string): ProviderContinuationState | null {
  try {
    return coreDecode(value);
  } catch (error) {
    rethrowFrameworkErrorAsHttp(error, 400);
  }
}

export function providerIdentityFromModel(model: Record<string, unknown>): ProviderIdentity {
  try {
    return coreProviderIdentityFromModel(model);
  } catch (error) {
    rethrowFrameworkErrorAsHttp(error, 502);
  }
}
