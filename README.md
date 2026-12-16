# Logix Freight - AI Logistics Operations Agent

An AI agent for logistics operations that checks shipment status through REST APIs (tool calling),
detects actual and predicted delays with a deterministic rule engine, and answers questions about
procedures and policies with RAG over an internal knowledge base.

> Status: work in progress - implemented phase by phase (see `SPEC` section 12).

## Quick start

```bash
make install     # uv sync (Python 3.12)
make seed        # generate data/seed/*.json
make run-mocks   # mock APIs on http://localhost:8001 (OpenAPI docs at /docs)
make test
make lint
```

Without GNU make (e.g. Windows), run the commands directly:

| Target | Command |
|---|---|
| install | `uv sync --python 3.12` |
| seed | `uv run python -m mock_apis.seed` |
| run-mocks | `uv run uvicorn mock_apis.main:app --port 8001` |
| test | `uv run pytest` |
| lint | `uv run ruff check . && uv run ruff format --check . && uv run mypy` |

## Mock APIs

| Method | Path |
|---|---|
| GET | `/v1/shipments/{tracking_id}`, `/v1/shipments/{tracking_id}/events` |
| GET | `/v1/shipments?status=&carrier_id=&destination=&priority=&limit=&offset=` |
| GET | `/v1/carriers`, `/v1/carriers/{carrier_id}` |
| GET | `/v1/disruptions?active=&location=&carrier_id=` |
| GET | `/v1/orders/{order_id}` |
| GET | `/v1/warehouses`, `/v1/warehouses/{id}` |
| POST/GET | `/v1/incidents` |

Chaos: `MOCK_LATENCY_MS` adds 0-N ms of latency, `MOCK_FAILURE_RATE` (0.0-1.0) returns
`503 UPSTREAM_UNAVAILABLE`. Demo IDs are listed in [data/seed/README.md](data/seed/README.md).
