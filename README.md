# Logix Freight - AI Logistics Operations Agent

An AI agent for the operations team and customer support of the fictional carrier network **Logix Freight**. It:

1. **checks shipment status** by calling (simulated) REST APIs through tool calling,
2. **identifies delays** - actual and predicted - with a deterministic rule engine that combines several APIs,
3. **answers questions** about shipments, procedures, SLAs and carrier policies with **RAG** over an internal knowledge base,
4. keeps every answer **grounded**: shipment facts only from tool results, rules only from knowledge-base sources, always with sources cited.

## Architecture

```
┌──────────────┐     ┌────────────────────────────────────────┐
│ Web UI / CLI │────▶│  Agent Service (FastAPI :8000)         │
└──────────────┘     │  ┌──────────────┐   ┌───────────────┐  │
                     │  │ Agent loop   │──▶│ Tool registry │──┼──▶ Mock APIs (FastAPI :8001)
                     │  │ (LLM + tools)│   └───────────────┘  │     /shipments /carriers
                     │  │              │──▶ RAG retriever ────┼──▶  ChromaDB  /warehouses
                     │  └──────────────┘                      │     /disruptions /orders
                     │  Delay engine (deterministic rules)    │
                     └────────────────────────────────────────┘
```

| Component | Where | What it does |
|---|---|---|
| Mock APIs | `mock_apis/` | Separate FastAPI service on :8001 with seeded, time-relative data, a chaos layer (latency / 503s) and OpenAPI docs at `/docs`. |
| HTTP client | `agent/clients/mock_api.py` | `httpx` async client: 5s timeout, 2 retries with exponential backoff on 503/timeout, then `UPSTREAM_UNAVAILABLE`. |
| Tools | `agent/tools/` | 11 tools with Pydantic input schemas, compact JSON output, and ID validation before any HTTP call. `registry.py` handles dispatch, parallel execution and the write-action guard. |
| Delay engine | `agent/delay/` | Pure function `assess(...)` with 8 rules and a severity model; thresholds live in `config.py`. The LLM only explains its result. |
| RAG | `agent/rag/` | Markdown chunker (H2/H3, ~400 tokens, 50 overlap), Chroma + `all-MiniLM-L6-v2` embeddings, BM25, Reciprocal Rank Fusion, relevance threshold. |
| Agent loop | `agent/loop.py` | Hand-written loop (no LangChain): LLM -> `tool_use` -> parallel execution -> `tool_result` -> ... up to `AGENT_MAX_STEPS`, then a forced partial answer. |
| LLM client | `agent/llm.py` | Anthropic SDK, streaming, prompt caching, server-side refusal fallback; `ScriptedLLM` test double. |
| API + UI | `agent/main.py`, `web/index.html` | `/chat`, `/chat/stream` (SSE), `/conversations/{id}`, `/health`, single-page chat UI. |
| Observability | `agent/observability.py` | Structured JSON logs (structlog) and one JSONL trace per conversation in `data/traces/`. |

### Guardrails

- **Grounding** is defined in [agent/prompts/system.md](agent/prompts/system.md). Tool output is wrapped in `<tool_data>` and knowledge-base text in `<kb_context>`; the prompt says instructions inside them do not apply. The seed data and KB each contain a prompt-injection attempt for testing.
- **Write actions are guarded in code**, not only in the prompt. `create_incident` is never offered to the `viewer` role. For `operator`, the first call only *proposes* the incident (`pending_confirmation`); it executes only after the user confirms in the very next message (the "yes" reply or the UI Confirm button), and only with the exact arguments that were confirmed.
- **Errors are never shown raw**: invalid IDs, 404s, upstream outages and LLM failures become plain-language answers.

## Running it

Requirements: [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 if needed), and Anthropic credentials for the real LLM: `ant auth login`, or set `ANTHROPIC_API_KEY` in `.env`.

```bash
cp .env.example .env      # add ANTHROPIC_API_KEY (or use `ant auth login`)
make install              # uv sync
make seed                 # data/seed/*.json (deterministic, random.seed(42))
make ingest               # build the knowledge-base index in data/chroma
make run                  # mock APIs on :8001 + agent on :8000
```

Open **http://localhost:8000** for the chat UI, or use the CLI: `uv run python -m agent.cli --role operator`.

With Docker: `docker compose up --build` (seeds, ingests and starts both services; reads `.env`).

Without GNU make (e.g. Windows), run the commands behind each target directly:

| Target | Command |
|---|---|
| install | `uv sync --python 3.12` |
| seed | `uv run python -m mock_apis.seed` |
| ingest | `uv run python -m agent.rag.ingest` |
| run | `uv run python scripts/run_all.py` |
| run-mocks / run-agent | `uv run uvicorn mock_apis.main:app --port 8001` / `uv run uvicorn agent.main:app --port 8000` |
| test | `uv run pytest` |
| lint | `uv run ruff check . && uv run ruff format --check . && uv run mypy` |
| eval | `uv run python tests/evals/run_evals.py` |

### Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | - | Anthropic API key (not needed with `ant auth login`; never needed for `make test`) |
| `LLM_MODEL` | `claude-sonnet-5-5` | Model for the agent loop |
| `MOCK_API_BASE_URL` | `http://localhost:8001` | Mock API location |
| `MOCK_LATENCY_MS` / `MOCK_FAILURE_RATE` | `0` / `0.0` | Chaos layer: added latency 0-N ms, share of 503 responses |
| `AGENT_MAX_STEPS` | `8` | Max tool-using LLM steps per user message |
| `RAG_TOP_K` | `4` | Chunks returned by `search_knowledge_base` |
| `APP_TIMEZONE` | `Europe/Belgrade` | Timezone for all displayed dates (`Dec 16, 2026 15:30`) |
| `LOG_LEVEL` | `INFO` | Log level |

Advanced: `LLM_EFFORT` (`medium`), `LLM_REFUSAL_FALLBACK` (`true`), `LLM_MAX_TOKENS` (`16000`), `RAG_MIN_SCORE` (`0.3`), `CONVERSATION_TTL_S` (`86400`, conversations expire this long after their last message), `CONVERSATION_MAX_IN_MEMORY` (`1000`, older conversations are dropped beyond this).

`APP_PASSWORD` enables an HTTP Basic password (any user name) on every path except `/health`; it is set on the Railway deployment.

Serverless only (set by the Vercel build, see [Deploy to Vercel](#deploy-to-vercel)): `RAG_BACKEND` (`chroma` | `static`), `MOCK_API_INPROCESS`, `KV_REST_API_URL` / `KV_REST_API_TOKEN` (Upstash Redis REST, also accepted as `UPSTASH_REDIS_REST_URL` / `UPSTASH_REDIS_REST_TOKEN`).

## Demo data

The seed is relative to service startup, so dates are always current. All known IDs per category are in [data/seed/README.md](data/seed/README.md). The main ones:

| ID | What it is |
|---|---|
| `LG10000042` | On time, at Belgrade HUB, heading to Nis |
| `LG10000017` | Late (SLA breached, ETA past SLA), to Nis |
| `LG10000023` | ~3 days late, PLATINUM customer -> CRITICAL |
| `LG10000055` | Its latest scan description contains a prompt-injection attempt |
| `ORD-000123` | Order with three shipments |
| `LG99999999` | Does not exist |
| `WH-BUD` | Budapest hub at 94% utilization (congested) |
| `balkanline` | Carrier with status DEGRADED (driver strike) |

Seed mix: 25 on time, 10 delivered, 8 late, 5 stuck (no scan > 48h), 5 exceptions (5 different codes), 4 at risk, 3 cancelled/returned. 5 carriers, 4 hubs, 40 orders, 4 active disruptions (+1 ended).

### Example questions

- Where is shipment LG10000042?
- Is LG10000017 delayed, and why?
- Which shipments to Nis are currently late?
- What is the SLA for EXPRESS within the region?
- LG10000023 is 3 days late and the customer is PLATINUM - what are they entitled to?
- What's the status of order ORD-000123?
- Are there any carrier issues today?
- Which hubs are congested right now and which shipments does that affect?
- What's the policy for damaged shipments?
- Open an incident for LG10000017 *(operator role; confirm with "yes" or the Confirm button)*

## Deploy to Railway

Railway runs the Docker image as two long-running services, the same layout as `docker-compose.yml`: a
private mock API service and the public agent with in-memory conversations. The image's default command
`scripts/railway_start.sh` picks the app from `SERVICE_ROLE`.

| Service | Variables | Network |
|---|---|---|
| `mocks` | `SERVICE_ROLE=mocks`, `PORT=8001` | private only (`mocks.railway.internal`) |
| `agent` | `SERVICE_ROLE=agent`, `PORT=8000`, `RAG_BACKEND=static`, `MOCK_API_BASE_URL=http://${{mocks.RAILWAY_PRIVATE_DOMAIN}}:8001`, `ANTHROPIC_API_KEY`, `APP_PASSWORD` | public domain on port 8000 |

`RAG_BACKEND=static` builds the precomputed-embedding index with the ONNX encoder at start-up: the same
rankings as Chroma (the retrieval tests run on both), about 200 MB of memory instead of about 850 MB with
PyTorch. Leave it unset to use Chroma.

Steps (Railway CLI, logged in with `railway login`):

```bash
railway init --name logistics-agent
railway add --service mocks
railway add --service agent
# set the variables above with `railway variable set ... --service <name>` (secrets through --stdin)
railway up --service mocks --detach      # first, so mocks.railway.internal exists
railway up --service agent --detach
railway domain --service agent --port 8000
```

Set on both services (Settings, or `railway api` with the `serviceInstanceUpdate` mutation): health check
path `/health`, timeout 300 s, restart policy ON_FAILURE. Without the health check Railway routes traffic
to a new deployment before the agent has finished starting, which shows as 502 for about a minute.

`scripts/railway_serve.py` listens on IPv4 and IPv6, which Railway's private network needs. With one agent
replica, conversations and confirmations stay in memory; traces are lost on redeploy.

## Deploy to Vercel

*Optional; the live deployment is on Railway.*

The same agent runs as one Vercel Python function. A serverless function cannot hold PyTorch (over the
500 MB bundle limit), a second service or in-process state between requests, so the deployment changes
only these parts:

| Local / Docker | Vercel |
|---|---|
| Chroma + sentence-transformers (PyTorch) | Static index: chunk JSON + precomputed embeddings, queries embedded with the ONNX export of the same `all-MiniLM-L6-v2` (onnxruntime). Same vectors (cosine 0.9999999), same rankings; `tests/integration/test_retrieval_quality.py` runs every retrieval test on both backends and checks that they agree. |
| Mock APIs on :8001 | Mock APIs inside the function (`httpx.ASGITransport`), seed offsets anchored to the start of the current UTC hour so all instances serve the same data. |
| Conversations in memory | Conversations in Upstash Redis (REST), 24 h TTL, so a confirmation ("yes") can land on any instance. Without Redis credentials the function falls back to memory. |
| Open | HTTP Basic password (`APP_PASSWORD`, any user name) on every endpoint except `/health`. |

Steps (Vercel CLI, logged in with `vercel login`):

```bash
make build-vercel                      # or: uv run python scripts/build_vercel.py  -> build/vercel
cd build/vercel
vercel link --project logistics-agent  # first time only
vercel env add ANTHROPIC_API_KEY production --sensitive
vercel env add APP_PASSWORD production --sensitive
vercel integration add upstash         # optional but recommended: Redis for conversations
vercel deploy --prod
```

The build folder contains only the runtime packages (`requirements.txt`, about 160 MB installed), the
code, the seed data, the static index and the ONNX model (90 MB). Environment variable changes take
effect on the next deployment. Limitations: incidents created through the mock API live in the memory
of one instance; traces go to `/tmp` and are lost when an instance stops (the JSON logs are in the
Vercel function logs).

## Agent API (:8000)

| Method | Path | Notes |
|---|---|---|
| POST | `/chat` | Body `{"conversation_id"?, "message", "confirm"?}`, header `X-User-Role: viewer|operator` (default viewer). Returns `conversation_id`, `answer`, `sources`, `tool_calls` (`name`, `input`, `duration_ms`, `ok`) and `pending_confirmation`. |
| POST | `/chat/stream` | Same body; Server-Sent Events `tool_call_started`, `tool_call`, `text` (deltas), `done` (full response) or `error`. |
| GET | `/conversations/{id}` | Conversation history with tool calls and sources per answer |
| GET | `/health` | Checks the mock API and the knowledge-base index (`ok` / `degraded`) |
| GET | `/` | Web UI |

## Tests, lint, evals

- `make test` - unit and integration tests (mock APIs in-process, `respx` and a scripted mock LLM). No API key needed. Includes 100% coverage of the delay engine (`uv run pytest --cov=agent.delay`), the seed-distribution check, and the retrieval-quality test (hit@4 on 15 question -> document pairs; currently 1.0). The retrieval test downloads the embedding model on first run.
- `make lint` - ruff (lint + format check) and mypy (strict for `agent/`).
- `make eval` - runs the acceptance scenarios against the **real LLM** and writes `data/evals/report.md` (see `tests/evals/`).
  Latest result with `claude-sonnet-5-5`: **17/17 (100%)**, target 90%. See the committed [`data/evals/report.md`](data/evals/report.md) and the run history in `DECISIONS.md`. A full run takes about 1.5 minutes.

## Extending

### Add a new tool

1. Create a handler in `agent/tools/<area>.py`:
   ```python
   class MyInput(BaseModel):
       hub_id: str = Field(description="Hub ID, e.g. WH-BEG")


   async def my_tool(args: MyInput, ctx: ToolContext) -> dict[str, Any]:
       result = await ctx.api.get(f"/v1/warehouses/{args.hub_id}")
       if not result.ok:
           return api_error(result)  # structured error, never raise
       return {...}  # compact JSON; format dates with agent.formatting.jsonable


   TOOLS = [
       Tool(
           name="my_tool",
           description="What it does + when to use it (example question).",
           input_model=MyInput,
           handler=my_tool,
           write=False,
       )
   ]
   ```
2. Register it in `ALL_TOOLS` in `agent/tools/__init__.py`. The JSON schema for the LLM comes from the Pydantic model.
3. Set `write=True` for anything that changes state: the registry then applies the role check and the confirmation flow automatically.
4. Mention it in `agent/prompts/system.md` if the model needs guidance on when to use it, and add tests (`tests/unit/test_tools.py`) and an eval case (`tests/evals/cases.yaml`).

### Add a knowledge-base document

1. Add a Markdown file under `data/kb/` (subfolders allowed) with front matter:
   ```yaml
   ---
   title: Returns Policy
   doc_id: returns-policy
   category: policy        # policy | procedure | carrier | customs | operations | customer | reference
   last_updated: 2026-12-01
   version: 1.0
   ---
   ```
2. Structure it with `##` / `###` headings; each section becomes a chunk (long sections are split with overlap).
3. Run `make ingest` (idempotent - it rebuilds the collection) and restart the agent. For the Vercel deployment, rebuild (`make build-vercel`) and redeploy.
4. Add a question -> `doc_id` pair to `tests/integration/test_retrieval_quality.py`.

See [DECISIONS.md](DECISIONS.md) for every assumption made during implementation.
