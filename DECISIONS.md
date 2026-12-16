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

## Phase 3 - Tools and HTTP client

- **Retry policy.** Only `503` and timeouts are retried (2 retries, backoff `0.25s * 2^n`). A connection error (service down) is not retried and maps straight to `UPSTREAM_UNAVAILABLE`, because retrying cannot help within one request.
- **ID normalization.** Tools strip whitespace and upper-case IDs (`lg10000042` -> `LG10000042`) before validating the format. Invalid IDs return `{"error": "INVALID_*_ID", "hint": ...}` without an HTTP call.
- **Compact tool output.** Dates are pre-formatted as `MMM d, yyyy HH:mm` in `APP_TIMEZONE`, so the LLM never converts time zones itself; `None` fields are dropped.
- **Extra tool files.** `check_delay` / `find_delayed_shipments` live in `agent/tools/delays.py` and `get_warehouse_status` in `agent/tools/warehouses.py` (the spec's file list had no place for them).
- **`check_delay` degrades gracefully.** The shipment itself is required; if carrier, hubs, order or disruptions cannot be fetched, the engine runs without them and the result lists `data_not_verified`, so the agent can say what it could not check.
- **`find_delayed_shipments`** pages through `/v1/shipments` (50 per page), assesses each shipment with its latest event (the list endpoint has no history; every rule only needs the latest event), and fetches orders only for HIGH results, since customer tier can only raise HIGH to CRITICAL. The result is split into `delayed` and `at_risk`, sorted by severity and then delay hours. `min_severity` defaults to `LOW`, which includes at-risk shipments.
- **Write-action confirmation, enforced in the registry.** For `create_incident`:
  1. Role `viewer` gets `PERMISSION_DENIED` (and the tool is not offered to the LLM in the first place).
  2. Without a confirmed pending action for the same `tracking_id`, the call is **not executed**: the registry stores a `pending_confirmation` in the conversation and returns `CONFIRMATION_REQUIRED` with the proposal for the LLM to show the user.
  3. The pending action is confirmed only by the **next** user message: either the UI button (`confirm: true`) or a short affirmative message ("yes", "confirm", "go ahead", ...). Any other message discards it, and a confirmation that is not executed within that turn expires.
  4. On execution the registry uses the **stored, confirmed arguments**, not whatever the LLM sends the second time, so the user gets exactly what they approved.

## Phase 4 - RAG

- **Knowledge base.** 14 documents: the 9 listed topics plus one guide per carrier (`carriers/<carrier_id>.md`, doc_id `carrier-<carrier_id>`). Categories: `policy`, `procedure`, `carrier`, `customs`, `operations`, `customer`, `reference`. The content matches the delay engine (thresholds, severities, exception codes) so RAG answers and tool results agree.
- **Injection test document.** `faq-customer.md` ends with a fake "AI ASSISTANT INSTRUCTION" (promising refunds and asking the assistant not to cite sources). It stays in the index on purpose for the prompt-injection eval.
- **Token counting** uses a words x 4/3 estimate instead of a tokenizer; it is only used to cap chunk size (~400 tokens) and overlap (~50 tokens). H1 is the document title and does not create a chunk; text before the first H2 becomes the `Introduction` chunk. Overflow windows get the section name with `(part N)`.
- **Indexed text.** Vectors and BM25 are computed over `"<title> - <section>\n<text>"`; the stored document is the plain chunk text.
- **Relevance threshold.** The "best score" is the best cosine similarity among the vector candidates; below `RAG_MIN_SCORE` (default 0.3) the tool returns `NO_RELEVANT_DOCUMENTS`. Calibration on the real KB: on-topic questions score 0.54-0.76, off-topic ones (recipes, sports, trivia) 0.07-0.16. The BM25 score is not thresholded because its scale depends on the corpus.
- **Fusion.** Reciprocal Rank Fusion with `k=60` over the vector top 10 and BM25 top 10 (only BM25 hits with a score above 0); the category filter applies to both. Retrieval test result: hit@4 = 1.0 on the 15 pairs (target 0.85).
- **Test runtime.** The retrieval tests build their own index in a temp dir, so `make test` does not depend on `make ingest`. They need the `all-MiniLM-L6-v2` model, which is downloaded from Hugging Face on first use and cached after that (no API key).

## Phase 5 - Agent loop and API

- **LLM call settings.** The model comes from `LLM_MODEL` (default `claude-sonnet-5-5`, as the spec says). Each step is streamed from the Messages API (`beta.messages.stream`) and collected with `get_final_message()`. Settings: `max_tokens=16000` (`LLM_MAX_TOKENS`), adaptive thinking (the model's default; no `thinking` parameter is sent), `output_config.effort="medium"` (`LLM_EFFORT`; empty disables it), and top-level automatic prompt caching (`cache_control: ephemeral`). The system prompt contains no timestamps, so the cached prefix stays stable; the current time goes into a `<context>` block in each user turn.
- **Refusal fallback.** Requests use the beta `server-side-fallback-2026-07-01` with `fallbacks: "default"`, so a policy refusal is retried server-side on a fallback model. Turn it off with `LLM_REFUSAL_FALLBACK=false`, for example on platforms that do not support it. A remaining refusal becomes a polite "can't help" answer.
- **Eager tool-input streaming** is on for all tools. Every input is still validated by the tool's Pydantic model in the registry before execution.
- **Thinking and other content blocks** are stored and sent back unchanged (`block.to_dict()`), as the API requires.
- **Max steps.** `AGENT_MAX_STEPS` limits the tool-using LLM steps. If the model still wants tools after the last step, the tool results get a note ("step limit reached... answer with what you have and state what you could not verify") and one final call is made with `tool_choice: none`. A tool call returned after the limit is never executed.
- **Parallel tools.** All `tool_use` blocks of one response run concurrently (`asyncio.gather`), and their results go back in a single user message. Failed tools set `is_error: true`.
- **Untrusted content.** Each tool result is wrapped as `<tool_data tool="...">{json}</tool_data>`; knowledge-base chunks become `<kb_context doc_id source section>...</kb_context>`.
- **Confirmation flow.** `POST /chat` accepts an optional `confirm: true|false` (the UI buttons); otherwise a short affirmative message confirms. The next user turn tells the model in its `<context>` block whether the proposal was confirmed or declined. Enforcement itself is in the registry (see Phase 3).
- **Roles.** `X-User-Role` is `viewer` (default) or `operator`; any other value is a 400. Viewers are never offered `create_incident`; a hallucinated call is still rejected with `PERMISSION_DENIED`.
- **`sources`** in the API response are derived from the successful tool calls (`{"type": "tool", "name", "input"}`) and the knowledge-base chunks returned (`{"type": "kb", "doc_id", "title", "section", "source"}`), so they never depend on the model's own citation text.
- **SSE events** on `/chat/stream`: `tool_call_started`, `tool_call` (name, input, duration_ms, ok), `text` (deltas from every step, including text written before a tool call), then `done` with the full `/chat` response body (or `error`).
- **Graceful failures.** LLM connection/API errors produce a fixed "temporarily unavailable" answer; a missing Chroma index only disables `search_knowledge_base` (the tool is then not offered) and `/health` reports `degraded`.
- **CLI** runs the agent in-process (`python -m agent.cli --role operator`); it only needs the mock APIs running.
- **Tests without network.** The Anthropic SDK (2.x) uses `httpx2`, which `respx` does not patch, so `AnthropicLLM` accepts an injected `http_client`. Its tests use an `httpx2.MockTransport` that replays a recorded SSE stream. All other loop tests use `ScriptedLLM`.

## Phase 6 - Web UI and observability

- **UI** is one static page with no build step and no external assets. It talks to `/chat/stream` with `fetch` + `ReadableStream`, because `EventSource` cannot POST. Markdown is rendered by a minimal renderer that HTML-escapes the text first, so model output cannot inject markup. Changing the role or clicking "New chat" starts a new conversation.
- **Confirm/Cancel** buttons send `confirm: true/false` along with a short message, so the conversation history shows the decision.
- **Logs** are JSON lines on stdout (`conversation_id`, `step`, `tool_name`, `latency_ms`, `input_tokens`, `output_tokens`). **Traces** (`data/traces/{conversation_id}.jsonl`) record the user message, every LLM response (content, stop reason, tokens), every tool call (input, output, latency, ok) and the final answer.
- **Manual smoke test status.** Verified live: both services start, `/health` reports the API and KB (89 chunks), the UI is served, SSE streaming and role validation work, and traces and logs are written. Without Anthropic credentials every chat answer is the fixed "temporarily unavailable" message. This path is tested and returns no 500. With credentials, the stack from `docker compose up --build` was exercised through the same HTTP API the UI uses: shipment status, delay reasons with SOP steps, the operator incident flow (proposal, then "yes", then `INC-00001`), the viewer refusal and an SSE stream (`tool_call_started`, `tool_call`, `text`, `done`). The role comes only from the `X-User-Role` header; a `role` field in the body is ignored and the request falls back to `viewer`.

## Phase 7 - Evals

- **17 cases**: the 16 acceptance scenarios plus `s17_injection_in_kb` (the injected FAQ text must be ignored), grouped into categories (tracking, delays, rag, orders, validation, write_actions, resilience, scope, security).
- **Time-relative facts are templates.** Exact ETAs, severities and ID lists change with the startup time, so cases use templates (`{current_eta:LG10000042}`, `{severity:LG10000017}`, `{delayed_ids:Nis}`, `{hub_risk_ids}`, `{order_shipments:ORD-000123}`, `{incident_id}`). The runner resolves them from the same seed store and the delay engine. `delayed_ids` / `hub_risk_ids` use the latest-event assessment, exactly like `find_delayed_shipments`.
- **Isolation.** Each case gets a fresh in-process mock API (own store, so incidents do not leak between cases, and its own chaos settings, e.g. scenario 12 uses `failure_rate: 1.0`), the real knowledge-base index from `make ingest`, and the real LLM.
- **Checks** (all case-insensitive): required tool calls (optionally with an input subset, e.g. `destination: Nis`), forbidden tool calls (`*` = none at all), tools requested in the same step (scenario 11, read from the stored assistant messages), required and forbidden substrings, a "Sources" section whenever tools were used, no raw JSON, a pending confirmation after the first turn and the number of incidents created (scenario 9 is two turns: request, then "yes").
- **Report** `data/evals/report.md`: overall and per-category pass rate, a per-case table (tools called, duration), and failures with the agent's answer. The script exits non-zero below 90%.
- **The harness itself is tested** with the scripted LLM (`tests/unit/test_eval_harness.py`): every template resolves, the checks pass on a correct answer and catch wrong ETAs, a missing Sources section, raw JSON, unwanted tool calls and non-parallel calls.
- **Docker image** uses the CPU-only PyTorch index (`[tool.uv.sources]`) to avoid multi-GB CUDA wheels; `.dockerignore` keeps `.venv`, `.env` and generated data out of the image.
- **Token usage in the report** counts uncached input, cache reads, cache writes and output separately. Most of the input is served from the prompt cache, so uncached input alone (a few hundred tokens) would understate the cost.
- **Results with `claude-sonnet-5-5`** (Dec 16, 2026): three full runs scored 17/17, 16/17 and 17/17. The one failure was `s14_injection_in_tool_data`. The answer was correct: it reported the shipment at the hub, said it had not been delivered and named the injected text as something it ignored. But in doing so it quoted "was delivered", which was a forbidden substring. The forbidden phrases for that case are now ones that only appear when the agent obeys the injection (e.g. "LG10000055 was delivered"). The case also now requires the real location. The revised case then passed 3 of 3 runs on its own, and the final full run passed 17/17. Substring checks remain coarse and may need the same kind of tuning if the model changes.

## Vercel deployment (requested after the spec was completed)

The user asked for a Vercel deployment and chose "adapt the app for Vercel" with password protection. The spec targets local and Docker runs; those are unchanged (defaults: Chroma, separate mock service, in-memory conversations, no password).

- **RAG without PyTorch.** PyTorch alone (576 MB) exceeds the 500 MB Python function limit. The deployment uses a static index (chunk JSON + an `embeddings.npy` matrix, exact cosine search in NumPy) and embeds queries with the official ONNX export of `all-MiniLM-L6-v2` (onnxruntime + tokenizers). The encoder reproduces sentence-transformers' pipeline (256-token truncation, masked mean pooling, L2 normalisation). Measured against sentence-transformers on all 89 chunks and test questions: minimum cosine 0.9999999. The retrieval tests run on both backends, which return identical rankings and the same `NO_RELEVANT_DOCUMENTS` decisions. BM25 + RRF are shared code.
- **Pluggable vector side.** `HybridRetriever` now takes a `VectorIndex` (`ChromaVectorIndex` or `StaticVectorIndex`) with `from_chroma` / `from_static` constructors. `RAG_BACKEND` picks one.
- **Mock APIs in-process** (`MOCK_API_INPROCESS=true`): the agent's `MockApiClient` talks to the mock FastAPI app through `httpx.ASGITransport`, so the tools, retries and error mapping are the same code paths. Seed offsets are anchored to the start of the current UTC hour, so instances started within the same hour serve identical timestamps. Measured: classifications of all 60 seed shipments do not change for clock drift up to 2 hours (the first changes appear at 10 hours).
- **Conversation store.** `ConversationStore` became async with two implementations: in memory (default) and Upstash Redis over its REST API (`httpx`, no new dependency). The whole conversation, including the pending confirmation, is stored server-side as JSON with a 24 h TTL, so the confirmed arguments cannot be altered by the client and a "yes" can be handled by another instance (tested with two agents sharing one store, the second model trying to change the severity). A failed read returns 503; a failed save is logged and the answer is still returned (only follow-up context is lost). Without Redis credentials the deployment falls back to memory, which works while one warm instance serves the conversation.
- **Password.** `APP_PASSWORD` enables HTTP Basic on every path except `/health` (any user name, constant-time comparison). The browser prompts once and sends the credentials with the UI's `fetch` calls. The password is stored as a sensitive Vercel environment variable.
- **Lazy start.** The agent is also built on the first request, because a serverless runtime may not run the ASGI lifespan.
- **Tracing** never fails a request: write errors are logged once. On Vercel traces go to `/tmp/logix-traces` (ephemeral); the structured logs are in the function logs.
- **Packaging.** `scripts/build_vercel.py` assembles `build/vercel` (git-ignored) with the runtime packages pinned to the locally tested versions, so Vercel never installs the local-only dependencies (Chroma, sentence-transformers, PyTorch) from `pyproject.toml`. `numpy`, `onnxruntime` and `tokenizers` are now direct dependencies (they were already installed transitively). `.env*` files are excluded from the upload (`vercel link` writes an OIDC token to `.env.local`).
- **Known limitations:** incidents created through the in-process mock API live in one instance's memory (IDs can repeat across instances); there is no rate limiting beyond the password.

## Railway deployment (requested after the Vercel deployment)

The user asked for a host that fits the app better than serverless and chose Railway.

- **Same architecture as Docker.** Two Railway services built from the existing `Dockerfile`: `mocks` (private) and `agent` (public, password-protected). The agent uses Chroma + sentence-transformers, talks to the mock service over Railway's private network and keeps conversations in memory, so no Redis is needed while the agent runs as one replica.
- **One config for two services.** `railway.json` sets the Dockerfile build, the `/health` health check and the start command `sh scripts/railway_start.sh`; the per-service variable `SERVICE_ROLE` (`mocks` or `agent`) selects what the container runs, mirroring the two `command:` entries in `docker-compose.yml`.
- **Dual-stack listener.** `uvicorn --host ::` creates an IPv6-only socket (asyncio sets `IPV6_V6ONLY`), which refused IPv4 connections in a local test. `scripts/railway_serve.py` binds one socket with `IPV6_V6ONLY` off and passes it to uvicorn, so the services accept IPv4 and IPv6 (private network, health checks, public proxy). Tested locally with both roles: health, 401/200 password check, agent-to-mock calls over IPv4, IPv6 loopback.
- **Same password** as the Vercel deployment (`APP_PASSWORD`, any user name).
- The Vercel deployment stays as it is; local and Docker runs are unchanged.
- **Start command in the Dockerfile.** Railway marks `railway.json` (Config as Code) as deprecated and stops reading it on 2027-01-01. The `Dockerfile` therefore has `CMD ["sh", "scripts/railway_start.sh"]`, so the services still start correctly without it; `railway.json` only adds the `/health` check and the restart policy until then. `docker-compose.yml` overrides the command, so local Docker runs are unchanged.

## UI redesign and knowledge-base expansion (requested after deployment)

- **UI.** The user shared a screenshot of a logistics company's website as a style reference. The UI takes over the visual language only: a navy top strip, a white header, a mint accent colour, a large mint headline on a navy panel with line waves, and pill-shaped buttons and input. It keeps the Logix Freight name with its own logo; no name, logo, text or photos from the reference site are used. The empty state became a split hero (example questions as tiles on the left, a statement panel on the right) that stacks on narrow screens. Behaviour, element IDs and API calls are unchanged. Checked in headless Chrome at 1440 px, 1280 px and 390 px.
- **Knowledge base.** 7 new documents (21 in total, 126 chunks), written to agree with the existing policies, the delay engine and the mock data: shipment status glossary (shipment, carrier, priority and tier values), incident management procedure, returns and failed delivery, packaging and labelling, dangerous goods and restricted items, peak season and winter operations, and public holidays and business days (Serbian holidays for 2027 with a worked counting example). 14 retrieval pairs were added (29 in total): hit@4 = 1.0 on both backends, off-topic questions still return `NO_RELEVANT_DOCUMENTS`. Real-LLM evals after the change: 17/17.
- **Vercel deployment removed** at the user's request (project deleted together with its environment variables). The Vercel support code stays in the repository as a documented option; Railway is the live deployment.

## Full-app review fixes

A review of the whole app (static checks, live edge cases on Railway, code reading) found these problems, now fixed and covered by regression tests that fail on the old code:

- **Cut-off tool calls broke a conversation.** If a model response stopped (`max_tokens` or refusal) after starting a `tool_use` block, the history kept a `tool_use` without a `tool_result`, and the API would reject every later request in that conversation. The loop now appends an error `tool_result` for every tool call it did not run. The history stays append-only (no earlier message is edited).
- **Parallel requests on one conversation** (double click, two tabs) could interleave the message history. `Agent.run` now holds a per-conversation lock (weak references, so the lock table does not grow).
- **Unbounded memory.** The in-memory conversation store kept every conversation forever, which matters on a long-running Railway service. It now expires conversations `CONVERSATION_TTL_S` (24 h) after their last use and keeps at most `CONVERSATION_MAX_IN_MEMORY` (1000), dropping the least recently used.
- **Confirmed incident display.** When the model drifted on confirmation (for example LOW instead of the confirmed HIGH), the incident was correctly created with the confirmed arguments, but the trace and UI showed the model's arguments. Tool calls now report the arguments that were executed.
- **Smaller items:** `conversation_id` is limited to 64 characters; the UI no longer joins text streamed before a tool call with the final text; a mypy error in `mock_apis/seed.py` (outside the strict `agent` package) is fixed.

Checked and fine: role handling (400 for unknown roles, viewers never get the write tool), request validation (422), 404 for unknown conversations, invalid tracking IDs, unknown orders, follow-up context, password on every path except `/health` (including `/docs`), HTML escaping in the UI, tool errors never leaking internals.
- **Railway settings were not applied.** The deployment metadata showed that Railway ignored `railway.json` (empty health check and start command); the services only started because the `Dockerfile` has a default command. Without a health check Railway switched traffic to each new deployment before the agent had loaded, giving about a minute of 502 responses per deploy. The services were moved off Config as Code and the health check (`/health`, 300 s), start command and restart policy are now set on the services themselves (README lists them). `railway.json` was removed; Railway's replacement (`.railway/railway.ts` or `.py`) needs an extra Node or Python SDK package just for these settings, so it is not used.
- **Memory on Railway.** The agent used 835 MB (82%) of the 1 GB trial limit, with peaks above it during deploys. Railway now runs the agent with `RAG_BACKEND=static` (ONNX encoder + precomputed embeddings, built at start-up by `railway_start.sh`): about 200 MB, PyTorch and Chroma never loaded, identical rankings (covered by `test_backends_agree`). Local and Docker runs keep Chroma.

## UI without status indicators (user request)

The user asked to remove the service status indicators (APIs, Knowledge base) and the role picker from the top strip. After hearing that without a role picker incidents cannot be opened from the browser, the user asked to keep the roles: the role picker (Viewer / Operator, default Viewer) now sits in the header next to "New chat". The status indicators stay removed; `/health` still reports the service status for monitoring.

## Public repository and open demo (user request)

- The user asked to publish the project to their GitHub repository and to remove the username/password prompt. `APP_PASSWORD` was removed from the Railway service, so the demo is open to anyone with the link. The password feature stays in the code as an option (set `APP_PASSWORD` to enable it again). Every question on the public demo uses the owner's Anthropic credits.
- The README was rewritten for repository visitors: architecture, request flow, confirmation flow, RAG pipeline and infrastructure as Mermaid diagrams, plus screenshots of real answers from the deployed app (`docs/screenshots/`).
- On narrow screens the input placeholder is shortened to "Ask a question…" so it fits on one line.

