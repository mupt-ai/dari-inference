import type { SerializedError } from "../../types.js";
import { serializeError } from "../../utils/errors.js";
import { sanitizeForLog } from "../../utils/progressLogger.js";

export function serializeErrorForArtifact(error: unknown): SerializedError {
  const serialized = serializeError(error);
  return {
    ...serialized,
    message: sanitizeForLog(serialized.message),
    ...(serialized.name === undefined ? {} : { name: sanitizeForLog(serialized.name) }),
    ...(serialized.stack === undefined ? {} : { stack: sanitizeForLog(serialized.stack) }),
  };
}
