export type Flags = Record<string, string | boolean | string[]>;

export interface ParsedCli {
  command: string;
  flags: Flags;
  positionals: string[];
}

export function parseCli(argv: string[]): ParsedCli {
  const [command, ...rest] = argv;
  if (!command) throw new Error("Missing command");

  const flags: Flags = {};
  const positionals: string[] = [];
  for (let index = 0; index < rest.length; index += 1) {
    const token = rest[index];
    if (token === undefined) continue;
    if (!token.startsWith("--")) {
      positionals.push(token);
      continue;
    }

    const raw = token.slice(2);
    const eq = raw.indexOf("=");
    const key = eq >= 0 ? raw.slice(0, eq) : raw;
    const inlineValue = eq >= 0 ? raw.slice(eq + 1) : undefined;
    const next = rest[index + 1];
    const value = inlineValue ?? (next && !next.startsWith("--") ? next : true);
    if (inlineValue === undefined && value === next) index += 1;
    addFlag(flags, key, value);
  }

  return { command, flags, positionals };
}

function addFlag(flags: Flags, key: string, value: string | boolean): void {
  const existing = flags[key];
  if (existing === undefined) {
    flags[key] = value;
  } else if (Array.isArray(existing)) {
    existing.push(String(value));
  } else {
    flags[key] = [String(existing), String(value)];
  }
}

export function stringFlag(flags: Flags, name: string, fallback?: string): string | undefined {
  const value = flags[name];
  if (value === undefined) return fallback;
  if (Array.isArray(value)) return value.at(-1);
  if (value === true) return "true";
  if (value === false) return "false";
  return value;
}

export function requiredStringFlag(flags: Flags, name: string): string {
  const value = stringFlag(flags, name);
  if (!value) throw new Error(`Missing --${name}`);
  return value;
}

export function stringValueFlag(flags: Flags, name: string): string | undefined {
  const value = flags[name];
  if (value === undefined) return undefined;
  const last = Array.isArray(value) ? value.at(-1) : value;
  if (typeof last !== "string" || last.length === 0) throw new Error(`--${name} requires a value`);
  return last;
}

export function stringListFlag(flags: Flags, name: string): string[] {
  const value = flags[name];
  if (value === undefined) return [];
  const rawValues = Array.isArray(value) ? value : [String(value)];
  return rawValues
    .flatMap((raw) => raw.split(","))
    .map((raw) => raw.trim())
    .filter(Boolean);
}

export function numberFlag(flags: Flags, name: string, fallback?: number): number | undefined {
  const value = stringFlag(flags, name);
  if (value === undefined) return fallback;
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) throw new Error(`--${name} must be a number, got ${value}`);
  return parsed;
}

export function booleanFlag(flags: Flags, name: string): boolean {
  const value = flags[name];
  if (value === undefined) return false;
  if (value === true) return true;
  if (value === false) return false;
  if (Array.isArray(value)) return value.length > 0;
  return !["0", "false", "no"].includes(value.toLowerCase());
}

export function assertKnownFlags(flags: Flags, allowed: readonly string[], command: string): void {
  const allowedSet = new Set(allowed);
  const unknown = Object.keys(flags).filter((flag) => !allowedSet.has(flag));
  if (unknown.length > 0) throw new Error(`Unsupported ${command} flag(s): ${unknown.map((flag) => `--${flag}`).join(", ")}`);
}
