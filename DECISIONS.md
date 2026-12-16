# Decisions and assumptions

Assumptions made where the spec was silent or ambiguous. Grouped by phase.

## Environment / tooling

- **Repository root = the project folder.** The spec shows a `logistics-agent/` folder; the workspace root plays that role.
- **uv is the package manager.** Python 3.12 is pinned (`requires-python = ">=3.12,<3.13"`); `uv` downloads it if the machine has another version.
- **Windows without `make`.** The Makefile is the primary interface. On machines without GNU make every target is a single `uv run ...` command, listed in the README.
- **`make run`** starts both services through `scripts/run_all.py` (cross-platform, no shell job control needed).

## Phase 1 - Domain model and mock APIs

- **One domain model definition.** The Pydantic models from section 5 live in `agent/domain.py`. `mock_apis/models.py` re-exports them and adds API-only models (error body, page, events response). The agent and the mock service share one definition of the API contract.
- **Route and locations.** `route` is an ordered list of city names that includes origin and destination (e.g. `["Novi Sad", "Belgrade", "Nis"]`). Tracking event locations are either the city (`"Nis"`) or its hub (`"Belgrade HUB"`).
- **Seed offsets.** Seed JSON stores timestamps as hour offsets in fields named `<field>_offset_h`; `mock_apis/store.py` converts them to absolute UTC timestamps relative to service startup. Keys starting with `_` (e.g. the generator's `_category` label) are dropped when loading.
- **Seed layout.** The generator assigns categories to IDs with `random.seed(42)` and pins the IDs used by the acceptance scenarios: `LG10000042` (on time), `LG10000017` (late, to Nis), `LG10000023` (~3 days late, PLATINUM customer), `LG10000055` (prompt injection inside its latest event description), `ORD-000123` (three shipments). Exact counts: 25 on time, 10 delivered (one of them delivered late), 8 late, 5 stuck, 5 exception, 4 at risk, 3 cancelled/returned.
- **Disruptions.** Five disruptions are seeded: the four active ones the spec asks for plus one that has already ended (to exercise `active=true`). The congested hub (`WH-BUD`, 94%) is Budapest, which also has an active `HUB_CAPACITY` disruption.
- **Carrier IDs** are lowercase slugs (`swiftpost`, `danube-express`, `balkanline`, `alpine-cargo`, `eurolink`); `balkanline` is `DEGRADED` (strike).
- **Search endpoint** returns `{"items", "total", "limit", "offset"}`; `limit` defaults to 20 and must be 1-50 (larger values are a 422). `destination` matches case-insensitively.
- **Error codes.** Invalid ID formats are `422 INVALID_TRACKING_ID` / `INVALID_ORDER_ID`; other request validation failures are `422 VALIDATION_ERROR`; unknown routes are `404 NOT_FOUND`.
- **Chaos layer** does not apply to `/health`, `/docs`, `/redoc` and `/openapi.json`, so health checks stay reliable when `MOCK_FAILURE_RATE=1.0`.
- **Disruption "active"** is evaluated against the real current time: `starts_at <= now < ends_at` (or no `ends_at`).
- **Incidents** get sequential IDs `INC-00001`, ...; creating one for an unknown shipment is a 404.

## Phase 2 - Delay engine

- **Closed shipments.** For `DELIVERED`, `CANCELLED` and `RETURNED`, only `DELIVERED_LATE` is evaluated; risk rules (disruption, carrier, hub, stale scan) are irrelevant once a shipment is closed.
- **`DELIVERED_LATE` is informational:** `is_delayed=False`, `at_risk=False`, `severity="NONE"`, but `delay_hours` carries the actual lateness (useful for compensation questions). The delivery time is the latest event's timestamp.
- **What counts as an actual delay.** `is_delayed` is true when `ETA_PAST_SLA`, `SLA_BREACHED` or `EXCEPTION_EVENT` fires. An exception is treated as an actual delay because the spec ranks it HIGH; `delay_hours` may then be 0.
- **`delay_hours`** for open shipments is `max(0, current_eta - promised, now - promised)` in hours, rounded to 0.1.
- **Severity boundaries:** `< 24h` MEDIUM, `24h <= x <= 72h` HIGH, `> 72h` CRITICAL. Only HIGH is upgraded to CRITICAL (priority `CRITICAL` or a `PLATINUM` customer).
- **Strict thresholds:** stale means the scan is *older than* the limit (exactly 12h is not stale); congestion means utilization *above* 0.9 (exactly 0.90 is not congested).
- **Remaining route** starts at the latest event's location (`"Belgrade HUB"` -> `Belgrade`), inclusive, through the destination. If the location is not on the route, the whole route is used. Both `DISRUPTION_ON_ROUTE` and `HUB_CONGESTION` look only at the remaining route; a disruption also matches when its `affected_carriers` contains the shipment's carrier. One reason is emitted per matching disruption or hub.
- **No events:** the last scan falls back to `created_at`.
- **Recommended action** comes from the severity (`RECOMMENDED_ACTIONS`); for exceptions, a code-specific sentence from `EXCEPTION_ACTIONS` is appended.
