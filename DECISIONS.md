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
