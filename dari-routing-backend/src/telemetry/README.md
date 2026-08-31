# Telemetry

This directory owns bounded routing telemetry derived from canonical
interactions and runtime outcomes.

## Layout

- Root modules implement the reporting pipeline and cross-cutting concerns:
  request reporting, usage, prefix state, scrubbing, background delivery, and
  benchmark replay.
- `conversations/` owns conversation-title eligibility, context, generation,
  and reporting.
- `requests/` owns content-free interaction metadata and retained normalized
  request encoding.
- `tools/` owns tool-call/result correlation and tool/skill event assembly.
- `skills/` owns skill evidence extraction. Shared dispatch is in
  `skills/observations.ts`; harness-specific extraction stays in its harness
  module. Codex catalog, path, and shell-command parsing live under
  `skills/codex/`.

Keep tests beside the implementation they cover. Import concrete modules
directly rather than adding barrel exports, so telemetry dependencies remain
visible at call sites. Protocol- or harness-specific inference must remain
bounded and fail closed when its identifying evidence is absent or ambiguous.
