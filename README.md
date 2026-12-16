# Logix Freight - AI Logistics Operations Agent

An AI assistant for the operations desk and customer support of **Logix Freight**, a fictional carrier
network in Serbia and the surrounding region. Staff ask questions in plain English; the agent:

1. **checks shipments, orders, carriers, hubs and disruptions** by calling REST APIs through tool calling,
2. **finds delays**, both actual and predicted, with a deterministic rule engine that combines several APIs,
3. **answers policy questions** (SLAs, claims, customs, escalation, returns...) with **RAG** over an internal knowledge base,
4. **opens incidents** for operators, always after an explicit confirmation,
5. keeps every answer **grounded**: shipment facts come only from tool results, rules only from the
   knowledge base, and every answer cites its sources.

**Live demo:** https://agent-production-925fec8b.up.railway.app (hosted on Railway)

![Home screen](docs/screenshots/01-home.png)

---

## Contents

- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [How a question is answered](#how-a-question-is-answered)
- [Components](#components)
- [Technology stack](#technology-stack)
- [Infrastructure and deployment](#infrastructure-and-deployment)
- [Running locally](#running-locally)
- [Using the app](#using-the-app)
- [Agent API](#agent-api)
- [Configuration](#configuration)
- [Tests, lint and evals](#tests-lint-and-evals)
- [Project structure](#project-structure)
- [Extending](#extending)

---

## Screenshots

All screenshots show real answers from the deployed app.

| Delayed shipments (live API data + delay engine) | Policy question (knowledge base with sources) |
|---|---|
| ![Delayed shipments to Nis](docs/screenshots/02-delayed-shipments.png) | ![Damaged shipments policy](docs/screenshots/03-knowledge-base.png) |

| Incident proposal (operator role, needs confirmation) | Mobile |
|---|---|
| ![Incident confirmation](docs/screenshots/04-incident-confirmation.png) | ![Mobile layout](docs/screenshots/05-mobile.png) |

Each answer has a **"What the agent did"** panel with every tool call (arguments, status, duration) and
the knowledge-base sections it used.

---

## Architecture

Two FastAPI services: the **agent service** (UI, API, agent loop, tools, RAG) and the **mock logistics
APIs** that stand in for the company's real systems. The agent calls Claude through the Anthropic API.

```mermaid
flowchart LR
    subgraph Clients
        UI["Web UI<br/>(web/index.html)"]
        CLI["CLI<br/>(agent/cli.py)"]
    end

    subgraph Agent["Agent service - FastAPI :8000"]
        API["HTTP API<br/>/chat, /chat/stream (SSE),<br/>/conversations, /health"]
        LOOP["Agent loop<br/>(agent/loop.py)"]
        MEM[("Conversation store<br/>in memory, TTL + LRU")]
        REG["Tool registry<br/>11 tools, role check,<br/>confirmation guard"]
        DELAY["Delay engine<br/>8 deterministic rules"]
        RAG["Hybrid retriever<br/>vectors + BM25 + RRF"]
        IDX[("KB index<br/>Chroma or static ONNX")]
        OBS["Observability<br/>JSON logs + JSONL traces"]
    end

    subgraph Mocks["Mock logistics APIs - FastAPI :8001"]
        EP["/shipments /orders /carriers<br/>/warehouses /disruptions /incidents"]
        SEED[("Seed data<br/>time-relative JSON")]
        CHAOS["Chaos layer<br/>latency, 503s"]
    end

    CLAUDE["Anthropic API<br/>Claude Sonnet 5.5"]

    UI --> API
    CLI --> LOOP
    API --> LOOP
    LOOP <--> MEM
    LOOP <-->|"messages, tool_use,<br/>streamed text"| CLAUDE
    LOOP --> REG
    REG --> DELAY
    REG --> RAG
    RAG --> IDX
    REG -->|"httpx, retries,<br/>timeouts"| EP
    EP --> SEED
    EP -.-> CHAOS
    LOOP -.-> OBS
```

### Design principles

- **The LLM decides, code enforces.** Claude chooses which tools to call and writes the answer, but
  delay classification, permissions and confirmations are plain Python that the model cannot bypass.
- **Grounding.** Tool output is wrapped in `<tool_data>` and knowledge-base text in `<kb_context>`; the
  system prompt ([agent/prompts/system.md](agent/prompts/system.md)) says instructions inside them are
  data, not commands. Both the seed data and the knowledge base contain a deliberate prompt-injection
  attempt, and the evals check that the agent ignores them.
- **Errors never reach the user raw.** Invalid IDs, 404s, upstream outages and LLM failures become
  plain-language answers.
- **No framework.** The agent loop is hand-written on top of the Anthropic SDK (no LangChain), so every
  step is visible and testable.

---

## How a question is answered

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant UI as Web UI
    participant API as Agent API
    participant L as Agent loop
    participant C as Claude (Anthropic API)
    participant T as Tools
    participant M as Mock APIs
    participant K as Knowledge base

    U->>UI: "Is LG10000017 delayed, and why?"
    UI->>API: POST /chat/stream (X-User-Role)
    API->>L: run(message, conversation, role)
    L->>C: system prompt + history + tool schemas
    C-->>L: tool_use: check_delay, search_knowledge_base
    API-->>UI: SSE tool_call_started
    par tools run in parallel
        L->>T: check_delay(LG10000017)
        T->>M: shipment, tracking, carrier, hubs, disruptions
        M-->>T: JSON
        T-->>L: delay assessment (severity, reasons, action)
    and
        L->>T: search_knowledge_base("delay handling HIGH")
        T->>K: hybrid search
        K-->>T: top chunks with sources
    end
    L->>C: tool_result blocks
    C-->>L: final answer (streamed)
    API-->>UI: SSE text deltas, then done (answer, sources, tool calls)
    UI-->>U: answer + "What the agent did"
```

The loop runs up to `AGENT_MAX_STEPS` (8) tool-using steps per message. At the limit it asks the model
for a final answer without tools and to say which parts it could not verify.

### Incident confirmation (write actions)

`create_incident` is the only tool that changes data. The registry enforces this flow in code:

```mermaid
stateDiagram-v2
    [*] --> Proposed: operator asks, model calls create_incident
    Proposed --> Executed: next message says yes, or Confirm button
    Proposed --> Discarded: any other reply, or Cancel button
    Executed --> [*]: incident INC-xxxxx created with the confirmed arguments
    Discarded --> [*]
    note right of Proposed
        Nothing is written yet.
        The proposal is stored server-side
        with the conversation.
    end note
```

- The **viewer** role never sees the tool at all; an **operator** gets a proposal first.
- The incident is created with **exactly the arguments the user confirmed**, even if the model changes
  them in its second call.
- A proposal survives only into the very next message.

---

## Components

| Component | Where | What it does |
|---|---|---|
| Mock APIs | `mock_apis/` | FastAPI service on :8001 with seeded, time-relative data (dates are always current), a chaos layer (random latency, 503s) and OpenAPI docs at `/docs`. |
| HTTP client | `agent/clients/mock_api.py` | Async `httpx` client: 5 s timeout, 2 retries with exponential backoff on 503/timeouts, then a structured `UPSTREAM_UNAVAILABLE` error. |
| Tools | `agent/tools/` | 11 tools with Pydantic input schemas (the JSON schema for Claude is generated from them), ID validation before any HTTP call, compact JSON output. |
| Delay engine | `agent/delay/` | Pure function `assess(...)`: 8 rules and a severity model; thresholds in `agent/delay/config.py`. The LLM only explains its result. 100% test coverage. |
| RAG | `agent/rag/` | Markdown chunker, embeddings, BM25, Reciprocal Rank Fusion and a relevance threshold (see below). |
| Agent loop | `agent/loop.py` | LLM -> `tool_use` -> parallel execution -> `tool_result` -> ... ; one run at a time per conversation. |
| LLM client | `agent/llm.py` | Anthropic SDK with streaming, prompt caching, `effort: medium` and server-side refusal fallback. `ScriptedLLM` test double. |
| API + UI | `agent/main.py`, `web/index.html` | REST + Server-Sent Events, single-page chat UI without a build step. |
| Memory | `agent/memory.py` | Conversations (history, pending confirmation) in memory with 24 h expiry and an LRU cap; an Upstash Redis store is available for serverless use. |
| Observability | `agent/observability.py` | Structured JSON logs (structlog) and one JSONL trace per conversation in `data/traces/` (every LLM step and tool call with latency). |

### Tools

| Tool | Purpose |
|---|---|
| `get_shipment_status` | Current status, location, promised date and ETA of one shipment |
| `get_tracking_history` | All scan events of a shipment |
| `search_shipments` | Filter shipments by status, destination, carrier... |
| `check_delay` | Runs the delay engine on one shipment (combines shipment, carrier, hub and disruption data) |
| `find_delayed_shipments` | Delay engine over many shipments, e.g. "late shipments to Nis" |
| `get_order` | Order with customer tier, items and its shipments |
| `get_carrier_status` | Carrier status (OPERATIONAL / DEGRADED / OUTAGE) and on-time rate |
| `get_warehouse_status` | Hub utilization and congestion |
| `get_active_disruptions` | Weather, border, strike and other disruptions on routes |
| `search_knowledge_base` | Hybrid search over the policy and procedure documents |
| `create_incident` | Opens an incident - **operators only, after confirmation** |

### Delay engine

Delay rules (`ETA_PAST_SLA`, `SLA_BREACHED`, `EXCEPTION_EVENT`) mark a shipment **delayed**; risk rules
(`DISRUPTION_ON_ROUTE`, `CARRIER_DEGRADED`, `HUB_CONGESTION`, `STALE_TRACKING`) mark it **at risk**;
`DELIVERED_LATE` covers closed shipments. Severity follows the SLA policy in the knowledge base:

| Severity | Rule |
|---|---|
| LOW | At risk only |
| MEDIUM | Delay below 24 h |
| HIGH | Delay of 24-72 h, or any exception event |
| CRITICAL | Delay above 72 h, or HIGH on a CRITICAL-priority shipment or for a PLATINUM customer |

### RAG pipeline

```mermaid
flowchart LR
    subgraph Ingest["Ingest (make ingest)"]
        MD["data/kb/*.md<br/>21 documents<br/>with front matter"] --> CH["Chunker<br/>H2/H3 sections,<br/>~400 tokens, 50 overlap"]
        CH --> EMB["all-MiniLM-L6-v2<br/>embeddings"]
        EMB --> STORE[("Chroma<br/>or static index")]
    end
    subgraph Query["Query (search_knowledge_base)"]
        Q["Question"] --> V["Vector search<br/>top 10"]
        Q --> B["BM25<br/>top 10"]
        V --> F["Reciprocal Rank Fusion<br/>k = 60"]
        B --> F
        F --> TH{"best cosine<br/>>= 0.3?"}
        TH -->|yes| R["Top 4 chunks<br/>with doc, section, source"]
        TH -->|no| N["NO_RELEVANT_DOCUMENTS"]
    end
    STORE -.-> V
```

The knowledge base has 21 documents (126 chunks): SLA policy, delay handling SOP, escalation matrix,
compensation, claims, customs, exception codes, hub operations, customer FAQ, one guide per carrier,
shipment status glossary, incident management, returns and failed delivery, packaging, dangerous goods,
seasonal operations and public holidays.

There are two interchangeable vector backends with **identical rankings** (a test runs every retrieval
question on both and compares them):

- **Chroma + sentence-transformers** (PyTorch): default for local and Docker runs.
- **Static index**: precomputed embeddings in NumPy, queries embedded with the ONNX export of the same
  model (onnxruntime). About 200 MB of memory instead of about 850 MB; used on Railway.

---

## Technology stack

| Area | Technology |
|---|---|
| Language and tooling | Python 3.12, [uv](https://docs.astral.sh/uv/), ruff, mypy (strict), pytest, respx |
| Web | FastAPI, Uvicorn, Pydantic v2, pydantic-settings, Server-Sent Events |
| LLM | Anthropic Python SDK, Claude Sonnet 5.5 (`claude-sonnet-5-5`): tool use, streaming, prompt caching |
| HTTP | httpx (async, retries, timeouts) |
| Retrieval | ChromaDB, sentence-transformers `all-MiniLM-L6-v2`, ONNX Runtime + tokenizers, rank-bm25, NumPy |
| Observability | structlog (JSON logs), JSONL traces |
| Frontend | Plain HTML, CSS and JavaScript (no build step), safe Markdown rendering |
| Containers and hosting | Docker, Docker Compose, Railway |

---

## Infrastructure and deployment

### Production: Railway

```mermaid
flowchart TB
    USER["Browser"] -->|"HTTPS<br/>agent-production-925fec8b.up.railway.app"| EDGE["Railway edge"]
    subgraph RW["Railway project: logistics-agent (production)"]
        subgraph AG["Service: agent (public, port 8000)"]
            A1["Docker image<br/>SERVICE_ROLE=agent<br/>RAG_BACKEND=static"]
        end
        subgraph MK["Service: mocks (private, port 8001)"]
            M1["Docker image<br/>SERVICE_ROLE=mocks"]
        end
        AG -->|"private network<br/>http://mocks.railway.internal:8001"| MK
    end
    EDGE --> AG
    AG -->|"HTTPS"| ANT["Anthropic API"]
    AG -.->|"model download at start-up"| HF["Hugging Face<br/>all-MiniLM-L6-v2 (ONNX)"]
```

- Both services are built from the same `Dockerfile`. Its default command,
  [`scripts/railway_start.sh`](scripts/railway_start.sh), starts the mock APIs or the agent depending on
  `SERVICE_ROLE`; the agent first builds its knowledge-base index.
- [`scripts/railway_serve.py`](scripts/railway_serve.py) listens on IPv4 and IPv6 (Railway's private
  network needs IPv6, health checks use IPv4).
- Health check `/health` (300 s timeout) on both services, so a new deployment only receives traffic
  once it is ready (no downtime during deploys). Restart policy: on failure.
- `ANTHROPIC_API_KEY` is stored as a Railway variable; it is never in the repository.

| Service | Variables | Network |
|---|---|---|
| `mocks` | `SERVICE_ROLE=mocks`, `PORT=8001` | private only (`mocks.railway.internal`) |
| `agent` | `SERVICE_ROLE=agent`, `PORT=8000`, `RAG_BACKEND=static`, `MOCK_API_BASE_URL=http://${{mocks.RAILWAY_PRIVATE_DOMAIN}}:8001`, `ANTHROPIC_API_KEY` | public domain on port 8000 |

Deploying your own copy (Railway CLI, after `railway login`):

```bash
railway init --name logistics-agent
railway add --service mocks
railway add --service agent
# set the variables from the table with `railway variable set KEY=value --service <name>`
# (pipe secrets: echo "$KEY" | railway variable set ANTHROPIC_API_KEY --stdin --service agent)
railway up --service mocks --detach      # first, so mocks.railway.internal exists
railway up --service agent --detach
railway domain --service agent --port 8000
```

Then set, on both services (Settings, or `railway api` with the `serviceInstanceUpdate` mutation): health
check path `/health`, timeout 300 s, restart policy ON_FAILURE.

### Local: Docker Compose

`docker compose up --build` starts the same two services on :8001 and :8000 (Chroma backend) and reads
`.env`.

### Optional settings

- **Password protection:** set `APP_PASSWORD` to require an HTTP Basic password (any user name) on
  every path except `/health`. The public demo runs without it.
- **Serverless (Vercel):** `scripts/build_vercel.py` builds a single-function bundle (static ONNX index,
  mock APIs in-process, conversations in Upstash Redis). See [DECISIONS.md](DECISIONS.md) for the details
  and trade-offs; the live deployment uses Railway.

---

## Running locally

Requirements: [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 if needed) and an Anthropic API
key for the real LLM (tests do not need one).

```bash
cp .env.example .env      # put your ANTHROPIC_API_KEY in .env
make install              # uv sync
make seed                 # data/seed/*.json (deterministic, random.seed(42))
make ingest               # build the knowledge-base index (data/chroma)
make run                  # mock APIs on :8001 + agent on :8000
```

Open **http://localhost:8000**, or use the CLI: `uv run python -m agent.cli --role operator`.

Without GNU make (for example on Windows), run the commands behind each target:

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

---

## Using the app

1. Open the app and pick a **Role** in the header:
   - **Viewer** (default): read-only questions.
   - **Operator**: can also open incidents.
2. Click an example card or type a question; press **Enter** to send (**Shift+Enter** for a new line).
3. Expand **"What the agent did"** under an answer to see the tool calls and knowledge-base sources.
4. To open an incident (operator): ask for it, check the proposal, then click **Confirm** (or reply
   "yes"). **Cancel** or any other reply discards it.
5. **New chat** starts a fresh conversation; changing the role also starts one.

### Demo data

Dates in the seed are relative to service start-up, so they always look current. All IDs are listed in
[data/seed/README.md](data/seed/README.md). The most useful ones:

| ID | What it is |
|---|---|
| `LG10000042` | On time, at the Belgrade hub, heading to Nis |
| `LG10000017` | Late (SLA breached, ETA past SLA), to Nis |
| `LG10000023` | About 3 days late, PLATINUM customer -> CRITICAL |
| `LG10000055` | Its latest scan description contains a prompt-injection attempt |
| `ORD-000123` | Order with three shipments |
| `LG99999999` | Does not exist |
| `WH-BUD` | Budapest hub at 94% utilization (congested) |
| `balkanline` | Carrier with status DEGRADED (driver strike) |

Seed mix: 60 shipments (25 on time, 10 delivered, 8 late, 5 stuck, 5 exceptions, 4 at risk, 3
cancelled/returned), 40 orders, 5 carriers, 4 hubs, 4 active disruptions.

### Example questions

- Where is shipment LG10000042?
- Is LG10000017 delayed, and why?
- Which shipments to Nis are currently late?
- What is the SLA for EXPRESS within the region?
- LG10000023 is 3 days late and the customer is PLATINUM - what are they entitled to?
- What's the status of order ORD-000123?
- Are there any carrier issues today?
- Which hubs are congested right now and which shipments does that affect?
- Can we ship lithium batteries?
- Open an incident for LG10000017 *(operator role)*

---

## Agent API

| Method | Path | Notes |
|---|---|---|
| POST | `/chat` | Body `{"conversation_id"?, "message", "confirm"?}`, header `X-User-Role: viewer\|operator` (default viewer). Returns `conversation_id`, `answer`, `sources`, `tool_calls` and `pending_confirmation`. |
| POST | `/chat/stream` | Same body; Server-Sent Events `tool_call_started`, `tool_call`, `text` (deltas), `done` (full response) or `error`. |
| GET | `/conversations/{id}` | Conversation history with tool calls and sources per answer |
| GET | `/health` | Status of the mock API and the knowledge-base index (`ok` / `degraded`) |
| GET | `/` | Web UI |
| GET | `/docs` | OpenAPI documentation |

Example:

```bash
curl -s https://agent-production-925fec8b.up.railway.app/chat \
  -H 'Content-Type: application/json' -H 'X-User-Role: viewer' \
  -d '{"message": "Where is shipment LG10000042?"}'
```

---

## Configuration

Settings come from environment variables or `.env` (see [.env.example](.env.example)).

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | - | Anthropic API key (not needed for tests) |
| `LLM_MODEL` | `claude-sonnet-5-5` | Model for the agent loop |
| `MOCK_API_BASE_URL` | `http://localhost:8001` | Mock API location |
| `MOCK_LATENCY_MS` / `MOCK_FAILURE_RATE` | `0` / `0.0` | Chaos layer: added latency 0-N ms, share of 503 responses |
| `AGENT_MAX_STEPS` | `8` | Max tool-using LLM steps per user message |
| `RAG_TOP_K` | `4` | Chunks returned by `search_knowledge_base` |
| `RAG_BACKEND` | `chroma` | `chroma` or `static` (ONNX, lower memory) |
| `APP_TIMEZONE` | `Europe/Belgrade` | Timezone for displayed dates |
| `APP_PASSWORD` | - | Optional HTTP Basic password for every path except `/health` |
| `LOG_LEVEL` | `INFO` | Log level |

Advanced: `LLM_EFFORT` (`medium`), `LLM_REFUSAL_FALLBACK` (`true`), `LLM_MAX_TOKENS` (`16000`),
`RAG_MIN_SCORE` (`0.3`), `CONVERSATION_TTL_S` (`86400`), `CONVERSATION_MAX_IN_MEMORY` (`1000`),
`MOCK_API_INPROCESS` and the Redis variables (serverless only).

---

## Tests, lint and evals

- **`make test`**: 182 unit and integration tests. Mock APIs run in-process, HTTP is mocked with `respx`
  and the LLM with a scripted test double, so no API key is needed. Includes 100% coverage of the delay
  engine, the seed-distribution check, the agent loop and API (roles, confirmations, SSE, robustness)
  and retrieval quality: hit@4 = 1.0 on 29 question -> document pairs, on both vector backends.
- **`make lint`**: ruff (lint + format check) and mypy (strict for `agent/`).
- **`make eval`**: 17 acceptance scenarios against the **real LLM** (status, delays, SLAs, compensation,
  incidents with both roles, malformed and unknown IDs, API outage, off-topic questions, prompt
  injection in tool data and in the knowledge base). Latest result: **17/17**, target 90%. Report:
  [data/evals/report.md](data/evals/report.md).

---

## Project structure

```text
agent/                  Agent service
  main.py               FastAPI app: /chat, /chat/stream, /conversations, /health, UI
  loop.py               Agent loop
  llm.py                Anthropic client and scripted test double
  memory.py             Conversations, confirmations, conversation stores
  service.py            Wiring (settings -> client, retriever, store, agent)
  cli.py                Command-line chat
  prompts/system.md     System prompt
  tools/                11 tools and the registry (roles, confirmation guard)
  delay/                Deterministic delay engine
  rag/                  Chunker, ingest, encoder (ONNX), hybrid retriever
  clients/mock_api.py   HTTP client with retries
mock_apis/              Mock logistics APIs (FastAPI), seed generator, chaos layer
web/index.html          Web UI
data/kb/                Knowledge base (Markdown)
data/seed/              Seed data (generated)
tests/                  unit/, integration/, evals/
scripts/                run_all.py, Railway start/serve scripts, Vercel build
docs/screenshots/       Screenshots used in this README
Dockerfile, docker-compose.yml, Makefile, pyproject.toml
DECISIONS.md            Every assumption and design decision
```

---

## Extending

### Add a tool

1. Write a handler in `agent/tools/<area>.py`:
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
2. Register it in `ALL_TOOLS` in `agent/tools/__init__.py`. The JSON schema for the model comes from the
   Pydantic model.
3. Set `write=True` for anything that changes state: the registry then applies the role check and the
   confirmation flow automatically.
4. Mention it in `agent/prompts/system.md` if the model needs guidance, and add tests
   (`tests/unit/test_tools.py`) and an eval case (`tests/evals/cases.yaml`).

### Add a knowledge-base document

1. Add a Markdown file under `data/kb/` with front matter:
   ```yaml
   ---
   title: Returns Policy
   doc_id: returns-policy
   category: policy        # policy | procedure | carrier | customs | operations | customer | reference
   last_updated: 2026-12-01
   version: 1.0
   ---
   ```
2. Structure it with `##` / `###` headings; each section becomes a chunk.
3. Run `make ingest` and restart the agent (on Railway: redeploy the `agent` service).
4. Add a question -> `doc_id` pair to `tests/integration/test_retrieval_quality.py`.

See [DECISIONS.md](DECISIONS.md) for every assumption and design decision made during implementation.
