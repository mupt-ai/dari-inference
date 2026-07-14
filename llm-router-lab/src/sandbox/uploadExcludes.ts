import { DEFAULT_UPLOAD_EXCLUDES, MANDATORY_UPLOAD_EXCLUDES } from "./defaults.js";

export { DEFAULT_PROJECT_UPLOAD_EXCLUDES, DEFAULT_UPLOAD_EXCLUDES, MANDATORY_UPLOAD_EXCLUDES } from "./defaults.js";

export function resolveUploadExcludes(uploadExcludes: readonly string[] | undefined): string[] {
  const mandatory = new Set(MANDATORY_UPLOAD_EXCLUDES);
  return [
    ...uniqueUploadExcludes(uploadExcludes ?? DEFAULT_UPLOAD_EXCLUDES).filter((pattern) => !mandatory.has(pattern)),
    ...MANDATORY_UPLOAD_EXCLUDES,
  ];
}

function uniqueUploadExcludes(patterns: readonly string[]): string[] {
  const seen = new Set<string>();
  const unique: string[] = [];
  for (const pattern of patterns) {
    if (seen.has(pattern)) continue;
    seen.add(pattern);
    unique.push(pattern);
  }
  return unique;
}
