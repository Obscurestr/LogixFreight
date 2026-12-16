# Logix Freight logistics agent. Requires uv (https://docs.astral.sh/uv/).
UV ?= uv
PY := $(UV) run python

.PHONY: install seed ingest run run-mocks run-agent test lint eval cov build-vercel deploy-vercel

install:
	$(UV) sync --python 3.12

seed:
	$(PY) -m mock_apis.seed

ingest:
	$(PY) -m agent.rag.ingest

run:
	$(PY) scripts/run_all.py

run-mocks:
	$(UV) run uvicorn mock_apis.main:app --port 8001

run-agent:
	$(UV) run uvicorn agent.main:app --port 8000

test:
	$(UV) run pytest

cov:
	$(UV) run pytest --cov=agent --cov=mock_apis --cov-report=term-missing

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(UV) run mypy

eval:
	$(PY) tests/evals/run_evals.py

# Serverless deployment (see README "Deploy to Vercel"). Needs the Vercel CLI, logged in.
build-vercel:
	$(PY) scripts/build_vercel.py

deploy-vercel: build-vercel
	cd build/vercel && vercel deploy --prod
