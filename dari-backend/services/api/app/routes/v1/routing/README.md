# Routing Activity Data

This directory exposes organization-scoped read APIs over routing telemetry. The
initial Activity Overview is intentionally limited to new OpenAI Chat
Completions traffic (`source_protocol = openai_chat`). It reads durable
`routing_requests` rows and never reads request or response blobs.

The read endpoint is:

```text
GET /v1/organizations/{organization_id}/routing/activity/overview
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

All queries are scoped by organization, selected time range, and
`source_protocol = openai_chat`. Optional router, API-key/person, model,
provider, and status filters are applied in SQL before aggregation.

- **Messages Sent** counts rows whose last Chat Completions message role was
  `user` (`request_kind = user_message`). A tool-result continuation is a model
  step but not a new user message.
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
organization, protocol, and time window, but not from the current dimension
filters, so a selected subset does not erase the other available choices.

## Persistence And Failure Semantics

Routing telemetry is reported separately from the client response. A completed
provider call can still be returned when telemetry ingestion fails; the runtime
logs that failure. The Activity API therefore describes successfully persisted
telemetry, not an independently reconciled provider invoice.

New rows carry `api_key_id`, `attributed_user_id`, `source_protocol`, and
`request_kind`. Those columns are nullable for rolling deployment compatibility.
Legacy rows with no protocol are excluded from the initial Chat Completions
Overview rather than guessed into the scope.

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
- Overview aggregation and its metric definitions are in
  `dari-backend/libs/application/src/agent_host/application/routing_activity.py`.
- The HTTP contract is exposed by
  `dari-backend/services/api/app/routes/v1/routing/activity.py`.
- Managed-credit billing is a separate path through
  `dari-routing-backend/src/telemetry/usage.ts` and `cost_events`.
