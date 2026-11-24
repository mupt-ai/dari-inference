# Routing Activity Data

This document describes the routing telemetry behind Activity: what each table
holds and how each Activity metric is defined. The control plane writes the
telemetry; the Activity read APIs live in the gateway
(`dari/packages/gateway/src/activity/`) and are served by the routing service,
which reads these tables through a read-only database role. Overview, shared
series, and conversation reads can aggregate any selected combination of the
supported source protocols. Models and People & Keys remain intentionally
limited to OpenAI Chat Completions traffic (`source_protocol = openai_chat`).
Tool and skill reads can aggregate structured child events across any selected
combination of supported protocols. Aggregate endpoints read durable metadata
and never read request or response blobs.

The read endpoints, on the routing service, are:

```text
GET /v1/organizations/{organization_id}/routing/activity/overview
GET /v1/organizations/{organization_id}/routing/activity/series
GET /v1/organizations/{organization_id}/routing/activity/models
GET /v1/organizations/{organization_id}/routing/activity/people-keys
GET /v1/organizations/{organization_id}/routing/activity/people-series
GET /v1/organizations/{organization_id}/routing/activity/conversations
GET /v1/organizations/{organization_id}/routing/activity/conversations/{conversation_ref}
GET /v1/organizations/{organization_id}/routing/activity/tools-skills
GET /v1/organizations/{organization_id}/routing/activity/tools-skills/detail
GET /v1/organizations/{organization_id}/routing/activity/tool-exchanges
```

## Sources Of Truth

`routing_requests` is the analytical source of truth for routed activity. Each
row represents one request received by the routing runtime. Selector metadata
and the selected provider execution are columns on that same row; they are not
separate request rows.

`cost_events` is the managed-credit billing ledger. A direct request that uses a
Dari-managed provider key writes both a `routing_requests` telemetry row and an
idempotent `cost_events` row. BYOK requests still write `routing_requests`, but
do not consume managed credits and therefore do not write a routing API
`cost_events` row.

Use `routing_requests` for Activity views because it contains managed and BYOK
traffic, request status, selected model/provider, cache buckets, router/API-key
attribution, and selector diagnostics. Use `cost_events` for credit balance and
billing-accounting views.

## IR-Native Request Metadata

The routing runtime derives `routing_requests.request_metadata` once from the
canonical `InteractionRequest`, after protocol ingress and before any
Chat-compatible provider projection. Chat Completions, OpenAI Responses, and
Anthropic Messages therefore persist the same versioned, protocol-neutral
shape.

`source_protocol` and `stream` remain direct `routing_requests` columns rather
than being duplicated inside this JSON object.

Schema version 1 contains only bounded structural facts:

- item counts by normalized message, reasoning, tool-call, tool-result,
  hosted-tool-call, and hosted-tool-result kind;
- message counts by normalized role;
- tool-call history and declared-tool counts by function, custom, and hosted
  kind;
- text and image counts within normalized message and tool-result items;
- provider-continuation-state counts by approved enum kind;
- booleans for instruction, reasoning-history, prompt-cache-key, and client
  user-field presence;
- approved control enums and booleans for reasoning, response format, tool
  choice, and parallel tool calls.

### Schema Evolution

The version identifies the shape and meaning of `request_metadata`; it does
not version the database schema, `InteractionRequest`, or the ingress
protocol. Existing rows without `schema_version` are legacy metadata, not
version 1.

Keep version 1 for compatible extraction or validation fixes. Optional,
additive fields may also remain version 1 when their absence is valid and all
existing fields retain the same meaning. Roll those additions out backend
first: the control plane must accept the optional field before the routing
runtime emits it.

Increment the version for incompatible changes, including renamed or removed
fields, changed field types or meanings, newly required fields, or a
reorganized structure. Add control-plane support for both versions before a
routing runtime emits the new one. Version-specific parsing belongs at the
ingest/read normalization boundary; Activity queries should consume one
normalized representation rather than branch on versions throughout the
application. If frequently queried metadata changes often, promote it to
typed database columns with a migration instead of accumulating JSON schema
versions.

It never contains text, tool or skill names, arguments, results, IDs, cache-key
values, continuation payloads, image bytes or URLs, client metadata, or
inferred labels. The same metadata is permitted on ZDR rows. Malformed optional
metadata is discarded without rejecting the parent routing-request report.
The fixed schema and bounded counts keep valid metadata well below the
application layer's existing 64 KB JSON-column cap.

`message_count`, `has_tools`, and `request_kind` are top-level projections from
the same extraction pass. Retained `client_request_json` and
`client_response_json` are separate non-ZDR content blobs; Activity aggregates
must not parse them as analytical metadata. The request blob remains a
Chat-compatible serialization for rolling compatibility and is not a claim
about the source protocol's native item graph.

Item, role, tool-call, and modality counts describe the complete history
submitted on that one request. They are snapshots, not additive invocation
events, and must not be summed across turns to count tool use. Actual
model-emitted tool invocations remain the responsibility of the structured
`routing_tool_skill_events` child rows. Top-level `instructions` are represented
by `instructions_present`; they are intentionally not counted as an item
content modality.

## Token And Cost Flow

1. The control plane resolves the router and supplies the selected models'
   configured Dari catalog rates as `model_prices`.
2. The routing runtime passes the selected model's rates to Pi. The catalog
   values take precedence over Pi's bundled registry values.
3. The provider returns usage. Pi normalizes it into fresh input, cache-read,
   cache-write, output, and total token buckets and applies the supplied rates.
4. The runtime reports token counts and decimal cost strings to the control
   plane. `RoutingRequestLogService` stores them in the provider columns of
   `routing_requests`.

For a model with known pricing, provider spend is:

```text
fresh input tokens * input rate / 1,000,000
+ cache-read tokens * cached-input rate / 1,000,000
+ cache-write tokens * cache-write rate / 1,000,000
+ output tokens * output rate / 1,000,000
```

When the catalog has no dedicated cached-input or cache-write rate, that bucket
uses the input rate. Missing model pricing is not treated as free usage:
`provider_pricing_known` is false and provider cost columns are null. Activity
spend sums only persisted provider costs, while priced and unpriced model-step
counts remain available in the response for diagnostics.

Both managed-key and BYOK Activity spend use the same Dari catalog rates. For
BYOK, this is a catalog-equivalent estimate and may differ from the customer's
provider invoice because discounts, commitments, taxes, and provider-side
adjustments are not visible to Dari.

The managed-key `cost_events.total_cost_usd` receives Pi's full total. Its
component schema currently has input, cached-input, reasoning, and output
columns but no cache-write columns, so cache-write cost can be included in the
total without appearing as a separate `cost_events` component. The complete
cache-write token and cost breakdown remains available on `routing_requests`.

## Overview Metrics

Overview queries are scoped by organization and selected time range across all
persisted source protocols. Optional router, API-key/person, model, provider,
and status filters are applied in SQL before aggregation.

- **Messages Sent** counts rows whose protocol-normalized request kind is
  `user_message`. A tool-result continuation is a model step but not a new user
  message.
- **Model Steps** counts routing request rows, including selector failures that
  reached telemetry ingestion.
- **Provider Tokens** sums persisted provider token buckets. It does not include
  selector-model tokens.
- **Provider Spend** sums `provider_total_cost_usd`. It never includes
  `selector_total_cost_usd` because Dari absorbs selector overhead.
- **Cache-Read Share** uses cache-read tokens divided by fresh input +
  cache-read + cache-write tokens.
- **Predicted Warm** uses `prefix_warm_tokens > 0`; provider-reported cache reads
  remain the actual cache evidence.
- **Top API Keys** groups by the API-key ID carried through router resolution.
  Person filtering and historical display use the request-time
  `routing_requests.attributed_user_id` snapshot introduced by the routing-key
  attribution flow. A later key reassignment does not rewrite past activity.
  The filter option for an individual key may show its current assignment,
  while selecting a person always follows the persisted request attribution.

The API uses `[from, to)` boundaries. Filter options are derived from the same
organization and time window, but not from the current dimension filters, so a
selected subset does not erase the other available choices. Filter options and
every general Activity view default to all supported protocols. The frontend
always sends an explicit `source_scope` so navigation and drilldowns retain the
selected protocol subset.

`source_scope` accepts `all`, one protocol, or a comma-separated subset of
`openai_chat`, `openai_responses`, and `anthropic_messages`. `all` means exactly
that supported set; it never removes the source-protocol predicate and therefore
does not include legacy null or unknown values. Conversation-derived metrics in
People & Keys and Models & Routing include `source_protocol` in their identity,
so identical client conversation IDs cannot merge across wire protocols.

## Conversations

Conversation list and shared-series queries apply the same `source_scope` and
dimension filters. Conversation grouping uses the exact composite identity:

```text
(source_protocol, session_marker, router_id, api_key_id, attributed_user_id)
```

`session_marker` is the nonempty persisted `agent_session_id` for recognized
harness traffic. It otherwise falls back to the nonempty `conversation_id`, then
to the routing-request row ID. A harness session ID is scoped to the client
session or thread and intentionally excludes the transcript prefix, so
compaction does not split Activity. `conversation_id` remains prefix-qualified
and identifies a context run within that session; cache and lease recovery
continue to require that narrower identity. The row-ID fallback leaves an
ungrouped request visible on its own rather than inferring a fuzzy relationship.
Including `source_protocol` prevents identifiers from merging Chat Completions,
OpenAI Responses, and Anthropic Messages traffic. Router, API-key, and
attributed-user boundaries remain part of the identity for the same reason.

The `dari pi` extension sends `x-pi-session-id` for Activity grouping and
`x-pi-request-kind` (`turn` or `compaction`) for the Main and Compaction streams.
The gateway leaves provider cache affinity unchanged; Pi summaries may use fresh
cache IDs while remaining in the same Activity session. Missing or unrecognized
request kinds remain Unknown, and existing stored requests are not reclassified.

The detail URL uses any routing-request ID from the group as its stable
`conversation_ref`. The backend derives that row's exact protocol-scoped group
and returns its context runs and persisted model steps, ordered by
`(received_at, id)`. Context runs remain separate in the response and UI; they
are not flattened into one interleaved timeline.
Imported history is not expanded into synthetic steps: one routed inference is
one timeline row. `message_count` on a step is the canonical interaction-message
count submitted on that request, not an OpenAI Responses item count or an
Anthropic content-block count.

Conversation titles remain enabled only for Chat Completions until title
eligibility is independently validated for Responses and Messages. The latter
protocols use their conversation identifier as the display fallback and do not
reuse a Chat title with a colliding identity.

For retained traffic, each request blob has an explicit representation marker.
Existing blobs are `chat_projection_v1`; new routing revisions write the
normalized canonical request as `interaction_request_v1`. Neither format is the
original protocol-native wire request. Retained responses remain
source-protocol-shaped, so supported user-visible Responses output items and
Anthropic content blocks render faithfully. Reasoning and thinking payload
blocks are not shown, but each timeline step displays its selected model's
thinking level when it was recorded.

The request format is versioned by decoding contract, not by every additive
field. Optional fields may be added to `interaction_request_v1` while existing
readers can ignore them. A new version is required when a reader must interpret
an existing field differently or when the required structure changes. Readers
reject unknown versions rather than guessing. Rows without retained request
content, including ZDR rows, have no request format. Deploy the API and frontend
readers before enabling a writer for a new format.

Steps written under ZDR expose metadata only. Mixed-retention groups may render
payloads for retained steps, while unavailable request, response, and selector
blobs never receive content URLs.

## Models And Routing Metrics

The Models & Routing endpoint uses the same organization, time, and optional
dimension filters as Overview, but remains restricted to Chat Completions. It
returns model/provider aggregates plus observed route changes. It does not read
request or response bodies.

- **Model Steps** counts persisted routing request rows for a selected route.
  Tool-result continuations are separate model steps because each continuation
  causes another model inference.
- **Observed Conversations** counts distinct `(router_id, api_key_id,
  attributed_user_id, conversation_id)` identities with a protocol-visible
  selected model and provider. Rows without a nonempty `conversation_id` remain
  in model totals but cannot contribute to conversation or transition metrics.
- **Observed Model Switches** counts adjacent requests in one observed
  conversation whose selected model or provider changed. Repeated use of the
  same route is not a switch.
- **Conversations With Switches** counts observed conversations containing at
  least one such adjacent route change.
- **Cross-Provider Switches** is the subset whose selected provider changed.
- **Conversations With Switches Rate** divides conversations with at least one
  switch by observed conversations. **Cross-Provider Switch Rate** divides
  cross-provider switches by all observed switches.
- **Tool Continuations** on a transition count switches whose destination
  request has `request_kind = tool_continuation`.
- **Provider Latency P95** is the discrete 95th percentile of positive,
  persisted `provider_latency_ms` values for the selected model/provider route.
- **Non-Completion** counts route rows whose persisted status is not
  `completed`. The response also returns this count divided by model steps as
  `non_completion_rate`. It is an execution outcome, not an output-quality
  score.
- **Provider Cost Per Step** divides known provider spend by all model steps,
  including unpriced steps. It is null when no step has known pricing; callers
  should inspect the priced and unpriced step counts for partial coverage.
- **Switch Share** divides one exact transition pair's occurrences by the
  summary's complete switch count.

Transition detection first orders protocol-visible selected routes by
`(received_at, id)` within each source-protocol-scoped observed conversation,
then compares adjacent rows. Router, API-key, and person filters constrain the
conversation stream before adjacency is computed. Model, provider, and status
filters apply to the destination request after adjacency is computed; this
preserves the actual previous route instead of inventing transitions across
filtered-out steps.

The response returns at most the 200 highest-volume exact transition pairs for
display, while summary switch counts cover every matching transition.
`transitions_truncated` reports whether the returned detail rows omit switches
included in that summary. The
frontend may group low-volume models into an explicitly labeled `Other Models`
node for a readable flow chart; the exact transition table remains ungrouped.

## People And Keys Metrics

The People & Keys endpoint groups selected Chat Completions, OpenAI Responses,
and Anthropic Messages request rows into two mutually exclusive identity types:

- A row with `attributed_user_id` contributes to that person's aggregate. This
  is the request-time attribution snapshot, so later API-key reassignment does
  not rewrite historical activity.
- A row without `attributed_user_id` contributes to its API key's aggregate.
  Shared and unassigned keys therefore remain visible without being credited to
  the user who originally created the key.
- A row with neither field contributes to one `Unattributed` aggregate.

Each person includes the distinct API keys observed for that person during the
selected range. Key labels, prefixes, and active/revoked/expired status are
joined from current key metadata; each key's `model_steps` still reflects only
request rows in the selected range. This lets the drawer show which assigned
keys produced the displayed person total without storing duplicate key labels
on every request.

**Conversations** counts distinct
`(source_protocol, router_id, api_key_id, session_marker)` tuples per identity.
`session_marker` uses the nonempty `agent_session_id`, then the nonempty
`conversation_id`, then the `routing_requests` row ID. The protocol component
prevents equal client IDs from merging across wire protocols. The fallback
keeps ungrouped requests visible as separate conversations rather than merging
unrelated traffic. Conversation
search also matches the Dari-generated `request_id` and the optional
caller-supplied `client_request_id` without reducing aggregates to only the
matching request row.

The bounded identity table and chart series are separate resources. The
`people-keys` endpoint owns search, sort, and pagination and does not compute
chart data. The `people-series` endpoint owns bucket selection and up to ten
comparison users. Changing a table page therefore does not reload charts, and
changing a chart selection does not rerun identity search queries.

The time series contains one row per active person and bucket. Active-people
charts count distinct `user_id` values per bucket; comparison charts sum the
same persisted messages, tokens, conversations, and provider spend shown in
the table. API-key-only traffic does not inflate active-person counts.

The People & Keys endpoint does not report tool invocations.
`routing_requests.has_tools`
only proves that tools were declared to the model; it does not prove that the
model selected or the harness executed one.

## Tools And Skills Metrics

Tools and Skills use structured `routing_tool_skill_events` child rows rather
than request/response JSON or `routing_requests.has_tools`. The routing runtime
extracts each model-emitted `tool_call` from the normalized provider output
before telemetry delivery and records its exact namespace-qualified name and
tool-call correlation identifier. `tool_call_id` is nullable for skill
events, historical rows, and rolling-deployment compatibility. A populated ID
proves which call the model emitted; it does not prove that a harness executed
the tool or returned a result. The child row does not store arguments, results,
request bodies, or response bodies.

For non-ZDR requests in all three supported source protocols, normalized
function and custom tool calls become emitted-call rows. Each row carries a
provider-neutral `exchange_context_hash`. A continuation request creates one
append-only `routing_tool_result_observations` row for each newly submitted
tool result. Chat Completions and Responses require the results to be the
trailing request items. Anthropic Messages instead considers tool results in
the current user turn so Claude Code reminder text after a result does not hide
the observation. An observation contains only the protocol `tool_call_id`, the
same exchange-context hash, and the normalized IR ordinal; it never stores the
tool result or arguments. Historical calls/results replayed earlier in a
full-context request are not observed again. Exact returned-result correlation
has been validated for Chat Completions, Responses, and Anthropic Messages,
including parallel and chained Claude Code tool loops.

Provider-hosted calls such as OpenAI `web_search_call` and Anthropic server
tool use are not included in current Tool totals. They have different execution
ownership and continuation semantics from harness-executed function/custom
calls. Activity excludes hosted calls until their event and continuation
semantics are implemented, rather than presenting them as ordinary harness
tools.

An emitted call and returned-result observation correlate only when both the
exchange-context hash and protocol call ID match and their parent requests have
the same organization, router, null-safe API-key identity, and source protocol.
The call must also have completed no later than the result request was received.
If multiple eligible calls have the same exact tuple, use the most recently
completed call; this deterministically handles a client reusing an ID without
turning the match into a fuzzy one. Do not join on a tool-call ID alone: clients
can reuse IDs in unrelated conversations and organizations. Missing hashes and
unknown IDs remain uncorrelated rather than falling back to fuzzy matching.

The observation table is intentionally append-only. A repeated result submission
produces another observation under its distinct request, while a retry of the
same telemetry report remains idempotent through `routing_requests.request_id`.
Because requests and reports are asynchronous, result telemetry may be inserted
before call telemetry without preventing later query-time correlation. A match
means only that Dari observed the harness submit a result; it is not evidence
that the tool executed or succeeded.

The tool-exchange endpoint is the canonical reader for that correlation. It
returns `matched`, `unmatched_call`, and `orphan_result` rows without reading
retained payloads. Matched and orphan rows enter the half-open `[from, to)`
window by the result request's `received_at`; unmatched calls enter by the call
request's `received_at`. A result in the window may therefore match a call from
before the window, while a call whose result arrives after `to` is still shown
as unmatched in that earlier window. This is a current observation view, not an
additive execution-success cohort.

Exact matching is resolved before model, provider, status, key-source, person,
or API-key display filters are applied. Matched and unmatched rows inherit
those filters from the call request; orphan rows inherit them from the result
request. Filtering out the globally selected call never causes a result to be
rematched to an older duplicate or relabeled as an orphan. Calls without a
correlation hash or protocol call ID remain visible as unmatched historical
rows, with a null `tool_call_id` where applicable.

For matched rows, `result_turnaround_ms` is the elapsed time from completion
of the request that emitted the call until Dari received the request carrying
its result. It includes client, harness, tool, and network time; it is not the
tool's execution duration.

Results are ordered deterministically and returned with bounded offset
pagination. Because telemetry may arrive late and correlation happens at read
time, pages are eventually consistent: a call can move from unmatched to
matched between page requests. Consumers that require a stable analytical
snapshot should fetch within a quiescent range rather than treating offsets as
a transaction snapshot.

The list endpoint returns:

- exact tool identities or normalized skill names with confirmed uses and
  catalog-matched skill-file reads reported separately;
- request-time person/shared-key attribution inherited through the parent
  `routing_requests` row;
- nonzero time-series buckets for at least the five highest-ranked items by
  default, adding items until they cover 90% of the selected metric or ten
  items are represented; ranking uses uses, file reads, or their combined
  activity according to `series_metric`. Callers may instead provide up to ten
  explicit `series_id` values; and
- an `aggregate_series` for Skills containing all filtered skill uses and file
  reads, independent of the sparse comparison series above.
- the same organization/time/dimension filter options used by Activity.

The detail endpoint returns one item's focused series, complete person/key
breakdown, and evidence sources. Skill detail also includes explicitly supplied
versions plus the exact capability ID, source protocol, and evidence mechanism
for each contributing origin. Skills with the same exact normalized name are
grouped across harnesses; their harness-scoped capability IDs remain available
only in this origin breakdown. Both endpoints apply the same selected
source-protocol set as the other Activity tabs and default to all supported
protocols.

Confirmed skill use is recorded only from explicit current-turn harness
evidence:

- Codex explicit `$skill` invocation is counted when a recognized Codex turn
  carries the harness-injected `<skill>` block. A matching current turn ID
  is used when present; the current CLI falls back to an exact `$skill` mention
  followed by the injected block in the same trailing user-input group. Plugin
  or extension injections may follow that block. The row stores a
  harness-scoped identity derived from the invoked skill name. The injected
  path is validated as evidence, but neither it nor the skill body is copied
  into the structured skill-event row. Existing retained-request policy is
  unchanged. Repeated wrappers for the same name and path are deduplicated;
  two explicitly selected same-name skills at distinct paths remain two use
  rows while sharing the stable name-based capability identity.
- Codex automatic skill-file loading is recorded separately from confirmed use
  when a recognized Codex turn emits an `exec_command` read whose operand exactly
  matches a `SKILL.md` file locator in the current developer/system skill
  catalog. Direct and shell-wrapped `cat`, `sed`, `nl`, `head`, `tail`, `bat`,
  `less`, `more`, and `awk` reads are recognized, along with equivalent
  PowerShell reads for Windows catalogs. The row is stored as `skill_load` with
  `skill_file_read` evidence and the correlated tool-call ID. The latest catalog
  replaces stale historical catalogs, and short locators are expanded only from
  the `### Skill roots` table in that same trusted block. Repeated reads of the
  same catalog path in one response produce one load row while distinct
  same-name installations remain separate observations. Each command remains
  an ordinary tool-call event. This records the model-emitted read command; it
  does not assert that a later client-side approval or filesystem execution
  succeeded. Running a script under a skill directory without reading
  `SKILL.md` is intentionally not labeled as a file read.
- Claude Code direct `/skill` invocation is counted from its adjacent
  command and loaded-skill blocks. Plugin-qualified and discovered
  directory-scoped names (for example, `plugin:skill` and
  `apps/web:deploy`) remain distinct skill identities. Backward-compatible
  `.claude/commands` invocations are counted only when Claude's own
  latest available-skills catalog snapshot corroborates the exact command
  envelope; a superseded catalog cannot keep a removed command eligible.
- Claude Code automatic activation is counted on the continuation request
  only after an exact `Skill` call ID has a non-error `Launching skill: ...`
  result and the harness supplies the corresponding loaded-skill block. The
  initial model-emitted `Skill` call remains an ordinary tool-call event, but
  is not counted as a skill use until the harness confirms activation. Exact
  Claude Code budget reminders appended to that result do not obscure the
  confirmation, and an already-loaded result immediately following the same
  direct command is not counted a second time.
- Claude Code model-selected fork-context activation is counted from its exact
  correlated launched or completed result. An interactive direct background
  launch is also counted from Claude's exact command, status, catalog, and
  structured `<forked-skill-launch>` evidence. Print-mode direct fork-context
  preload has no equally reliable name marker and remains excluded.
- Chat Completions counts an exact current-turn Pi-style `/skill:name`
  expansion: a full `<skill name="..." location="...">` message with Pi's
  relative-reference header, nonempty instructions, and optional arguments.
  The signal is intentionally harness-unattributed because Chat Completions
  does not carry a validated Pi identity. Ordinary skill prose, partial
  wrappers, and historical expansions on tool continuations are excluded.
- A Pi skill-file read is recorded separately from confirmed use when the
  current model response emits a `read` call whose path exactly matches a named
  location in Pi's `<available_skills>` system-prompt catalog. It is stored as
  `skill_load` with `skill_file_read` evidence; it does not increase the
  confirmed-use count. The correlated read remains an ordinary tool-call event
  as well. Unlisted `SKILL.md` reads, catalog text in user messages, and skill
  reads merely quoted inside compaction transcripts are excluded.

Availability catalogs by themselves, declared tools, prompt-text mentions,
skill-like tool names, failed activation attempts, historical full-context
replay, and generic Responses or Messages clients are not counted. Print-mode
direct Claude Code fork-context skill preload currently has no unambiguous
provider-visible current-turn marker, so it remains excluded. Every skill row
retains the mechanism that produced it: `skill_content_injection`,
`skill_command_expansion`, or `skill_tool_activation` for confirmed uses, and
`skill_file_read` for a catalog-matched read. Codex, Claude Code, and Pi do not
currently supply a reliable skill version, so `skill_version` remains null.
These signals support operational analytics; recognizing a harness and its
wire structure is not authentication and must not be used as billing evidence.

Under effective ZDR, the runtime sends no named tool/skill child events and no
tool-result observations because protocol call IDs can reveal workflow intent.
The parent request and its content-free usage/cost metadata are still recorded
under the existing ZDR policy. Anonymous ZDR-safe correlation is deferred.

## Persistence And Failure Semantics

Routing telemetry is reported separately from the client response. A completed
provider call can still be returned when telemetry ingestion fails; the runtime
logs that failure. The Activity API therefore describes successfully persisted
telemetry, not an independently reconciled provider invoice.

New rows carry `api_key_id`, `attributed_user_id`, `source_protocol`, and
`request_kind`. Those columns are nullable for rolling deployment compatibility.
Legacy rows with no supported protocol are excluded from Activity rather than
guessed into a selected scope.

`routing_requests.request_id` is a Dari-generated UUID for one execution
attempt. It is returned to the caller as `X-Request-Id` and remains the existing
telemetry-delivery deduplication key. A caller-provided `X-Request-Id` is stored
separately as nullable `client_request_id` for search and correlation; it never
controls row identity, so reusing it cannot collapse separate inference calls.
This is not inference idempotency: Dari does not suppress provider execution
based on either header or field.

## Implementation References

- Router resolution carries API-key attribution in
  `dari-backend/libs/application/src/agent_host/application/routing.py`.
- The routing runtime classifies requests and reports normalized provider usage
  in `dari-routing-backend/src/telemetry/report.ts`.
- Control-plane persistence is owned by
  `dari-backend/libs/application/src/agent_host/application/routing_logs.py`.
- Tool/skill aggregation and identity drilldown are in
  `dari/packages/gateway/src/activity/tool_skill_activity.ts`.
- Overview aggregation and its metric definitions are in
  `dari/packages/gateway/src/activity/core.ts`.
- The HTTP contract is exposed by `dari/packages/gateway/src/activity/routes.ts`.
- The routing service says who an Activity caller is and serves retained
  payloads itself; the control plane only stores `dari traces import` uploads in
  `dari-backend/services/api/app/routes/internal/activity.py`.
- Managed-credit billing is a separate path through
  `dari-routing-backend/src/telemetry/usage.ts` and `cost_events`.
