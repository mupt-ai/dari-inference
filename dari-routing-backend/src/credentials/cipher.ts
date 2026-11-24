import { gcpAccessToken } from "../gcp/token";

type Env = Record<string, string | undefined>;

/**
 * Encrypts and decrypts stored credentials byte-for-byte like the control
 * plane's `credential_ciphers.py`: rows either side writes, the other reads.
 * Ciphertext is standard base64 text; plaintext is UTF-8; there is no AAD.
 */
export type CredentialCipher = {
  encrypt(plaintext: string): Promise<{ ciphertext: string; keyName: string }>;
  /** `keyName` is the row's `kms_key_name`, the key that encrypted it. */
  decrypt(ciphertext: string, keyName: string): Promise<string>;
};

const INSECURE_KEY_NAME = "test-kms://local";
const DECRYPT_CACHE_MAX_ENTRIES = 1024;

/**
 * The cipher `CREDENTIALS_CIPHER_BACKEND` names: `kms` (the default) or
 * `insecure` for tests. `keyName` is the key it encrypts with, which also
 * opens what the control plane seals (`_unseal` decrypts with its own key).
 */
export function credentialCipher(env: Env = process.env): CredentialCipher & { keyName: string } {
  const backend = env.CREDENTIALS_CIPHER_BACKEND?.trim() || "kms";
  if (backend === "insecure") return { ...insecureCipher, keyName: INSECURE_KEY_NAME };
  if (backend !== "kms") throw new Error(`Unknown CREDENTIALS_CIPHER_BACKEND ${JSON.stringify(backend)}.`);
  const keyName = env.CREDENTIALS_KMS_KEY_NAME?.trim();
  if (!keyName) throw new Error("CREDENTIALS_KMS_KEY_NAME is not configured.");
  return { ...kmsCipher(keyName), keyName };
}

// InsecureTestCredentialCipher: base64 of the UTF-8 bytes, key name ignored.
const insecureCipher: CredentialCipher = {
  async encrypt(plaintext) {
    return { ciphertext: Buffer.from(plaintext, "utf8").toString("base64"), keyName: INSECURE_KEY_NAME };
  },
  async decrypt(ciphertext) {
    return utf8(Buffer.from(ciphertext, "base64"));
  },
};

function kmsCipher(keyName: string): CredentialCipher {
  // Decrypts repeat for every request that uses a credential; like the
  // control plane, keep recent plaintexts and share one call per ciphertext.
  const cache = new Map<string, string>();
  const inFlight = new Map<string, Promise<string>>();

  return {
    async encrypt(plaintext) {
      const body = await kmsCall(`${keyName}:encrypt`, { plaintext: Buffer.from(plaintext, "utf8").toString("base64") });
      if (typeof body.ciphertext !== "string") throw new Error("Cloud KMS answered an encrypt without ciphertext.");
      return { ciphertext: body.ciphertext, keyName };
    },
    async decrypt(ciphertext, rowKeyName) {
      const cacheKey = `${rowKeyName}\u0000${ciphertext}`;
      const cached = cache.get(cacheKey);
      if (cached !== undefined) {
        cache.delete(cacheKey);
        cache.set(cacheKey, cached);
        return cached;
      }
      let pending = inFlight.get(cacheKey);
      if (!pending) {
        pending = kmsCall(`${rowKeyName}:decrypt`, {
          // Re-encode so the bytes sent are exactly what Python's b64decode reads.
          ciphertext: Buffer.from(ciphertext, "base64").toString("base64"),
        }).then((body) => {
          if (typeof body.plaintext !== "string") throw new Error("Cloud KMS answered a decrypt without plaintext.");
          return utf8(Buffer.from(body.plaintext, "base64"));
        });
        inFlight.set(cacheKey, pending);
        pending.then(
          (plaintext) => {
            inFlight.delete(cacheKey);
            cache.set(cacheKey, plaintext);
            if (cache.size > DECRYPT_CACHE_MAX_ENTRIES) cache.delete(cache.keys().next().value!);
          },
          () => inFlight.delete(cacheKey),
        );
      }
      return await pending;
    },
  };
}

async function kmsCall(resource: string, payload: Record<string, string>): Promise<Record<string, unknown>> {
  const response = await fetch(`https://cloudkms.googleapis.com/v1/${resource}`, {
    method: "POST",
    headers: { authorization: `Bearer ${await gcpAccessToken()}`, "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    // The body names the key and the reason, never the plaintext.
    throw new Error(`Cloud KMS ${resource.slice(resource.lastIndexOf(":") + 1)} failed with status ${response.status}: ${await response.text()}`);
  }
  return (await response.json()) as Record<string, unknown>;
}

// Python's bytes.decode("utf-8") raises on invalid bytes and keeps a leading
// BOM; so does this.
function utf8(bytes: Uint8Array): string {
  return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
}
