import { brotliDecompressSync, gunzipSync, inflateSync } from "node:zlib";

import { HttpError } from "../http/errors";

const MAX_JSON_REQUEST_BYTES = 32 * 1024 * 1024;
const MAX_CONTENT_ENCODING_LAYERS = 3;

export async function parseJsonRequest<T extends Record<string, unknown>>(request: Request): Promise<T> {
  let payload: unknown;
  try {
    payload = JSON.parse(await requestText(request));
  } catch (error) {
    if (error instanceof HttpError) throw error;
    throw new HttpError(400, "Request body must be valid JSON.", "invalid_request_error");
  }
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
    throw new HttpError(400, "Request body must be a JSON object.", "invalid_request_error");
  }
  return payload as T;
}

async function requestText(request: Request): Promise<string> {
  const contentLength = request.headers.get("content-length");
  if (contentLength !== null) {
    const parsed = Number(contentLength);
    if (Number.isFinite(parsed) && parsed > MAX_JSON_REQUEST_BYTES) {
      throw new HttpError(413, "Request body is too large.", "request_entity_too_large");
    }
  }
  let bytes: Uint8Array<ArrayBufferLike> = new Uint8Array(await request.arrayBuffer());
  assertWithinRequestLimit(bytes);
  const encodings = contentEncodings(request.headers.get("content-encoding"));
  if (encodings.length > MAX_CONTENT_ENCODING_LAYERS) {
    throw new HttpError(415, "Too many Content-Encoding layers.", "unsupported_content_encoding", "content-encoding");
  }
  for (const encoding of encodings.reverse()) {
    bytes = decodeContentEncoding(bytes, encoding);
    assertWithinRequestLimit(bytes);
  }
  return new TextDecoder().decode(bytes);
}

function contentEncodings(header: string | null): string[] {
  if (!header) return [];
  return header
    .split(",")
    .map((value) => value.trim().toLowerCase())
    .filter((value) => value && value !== "identity");
}

function decodeContentEncoding(bytes: Uint8Array<ArrayBufferLike>, encoding: string): Uint8Array<ArrayBufferLike> {
  if (encoding === "zstd") return copiedBytes(Bun.zstdDecompressSync(bytes));
  if (encoding === "gzip" || encoding === "x-gzip") return copiedBytes(gunzipSync(bytes));
  if (encoding === "deflate") return copiedBytes(inflateSync(bytes));
  if (encoding === "br") return copiedBytes(brotliDecompressSync(bytes));
  throw new HttpError(415, `Unsupported Content-Encoding '${encoding}'.`, "unsupported_content_encoding", "content-encoding");
}

function copiedBytes(value: Uint8Array<ArrayBufferLike>): Uint8Array<ArrayBufferLike> {
  const copy = new Uint8Array(value.byteLength);
  copy.set(value);
  return copy;
}

function assertWithinRequestLimit(bytes: Uint8Array<ArrayBufferLike>): void {
  if (bytes.byteLength > MAX_JSON_REQUEST_BYTES) {
    throw new HttpError(413, "Request body is too large.", "request_entity_too_large");
  }
}
