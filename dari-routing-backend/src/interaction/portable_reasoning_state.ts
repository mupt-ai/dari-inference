import {
  decodeUntrustedPortableReasoningState as coreDecode,
  encodePortableReasoningState as coreEncode,
  type PortableReasoningState,
} from "@dari/router-core";

import { rethrowFrameworkErrorAsHttp } from "../http/errors";

export type { PortableReasoningState } from "@dari/router-core";

export function encodePortableReasoningState(state: PortableReasoningState): string {
  try {
    return coreEncode(state);
  } catch (error) {
    rethrowFrameworkErrorAsHttp(error, 500);
  }
}

export function decodeUntrustedPortableReasoningState(value: string): PortableReasoningState | null {
  try {
    return coreDecode(value);
  } catch (error) {
    rethrowFrameworkErrorAsHttp(error, 400);
  }
}
