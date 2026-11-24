// Python's str semantics for the control plane's boundary helpers
// (contracts/helpers/strings.py): lengths and slices count code points, and
// whitespace is what `str.isspace` accepts (which, unlike JS `\s`, excludes
// U+FEFF and includes U+001C..U+001F and U+0085).
const PY_SPACE = "\\t\\n\\v\\f\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000";
const PY_STRIP = new RegExp(`^[${PY_SPACE}]+|[${PY_SPACE}]+$`, "g");
const PY_RSTRIP = new RegExp(`[${PY_SPACE}]+$`);
const PY_WHITESPACE_RUN = new RegExp(`[${PY_SPACE}]+`);
const BIDI_CONTROLS = /[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g;
const CONTROL_CHARACTER = /\p{Cc}/gu;

/** Length in code points, as Python's `len`. */
export function codePointLength(value: string): number {
  let length = 0;
  for (const _ of value) length += 1;
  return length;
}

function codePointSlice(value: string, end: number): string {
  return Array.from(value).slice(0, end).join("");
}

/** `clip_optional_string`: stripped, blank as null, truncated to `maxChars`. */
export function clipOptionalString(value: string | null, maxChars: number): string | null {
  if (value === null) return null;
  const normalized = value.replace(PY_STRIP, "");
  if (!normalized) return null;
  return codePointSlice(normalized, maxChars);
}

/** `clip_optional_display_string`: one line of display text, ellipsized past `maxChars`. */
export function clipOptionalDisplayString(value: string | null, maxChars: number): string | null {
  if (value === null) return null;
  const normalized = value
    .normalize("NFC")
    .replace(BIDI_CONTROLS, "")
    .replace(CONTROL_CHARACTER, " ")
    .split(PY_WHITESPACE_RUN)
    .filter((part) => part !== "")
    .join(" ");
  if (!normalized) return null;
  if (codePointLength(normalized) <= maxChars) return normalized;
  return `${codePointSlice(normalized, maxChars - 1).replace(PY_RSTRIP, "")}…`;
}

/** `json.dumps(value, separators=(",", ":"))` with its default `ensure_ascii=True`. */
export function asciiJson(value: unknown): string {
  return JSON.stringify(value).replace(
    // Python escapes everything outside printable ASCII, DEL included.
    /[\u007f-\uffff]/g,
    (character) => `\\u${character.charCodeAt(0).toString(16).padStart(4, "0")}`,
  );
}
