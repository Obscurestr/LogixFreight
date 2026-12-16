#!/bin/sh
# Start command for Railway (railway.json). Both services are built from the
# same Dockerfile; SERVICE_ROLE picks which one this container runs, matching
# the two services in docker-compose.yml. railway_serve.py listens on IPv4
# and IPv6, which Railway's private network needs.
set -e
PORT="${PORT:-8000}"
case "${SERVICE_ROLE:-agent}" in
  mocks)
    python -m mock_apis.seed
    exec python scripts/railway_serve.py mock_apis.main:app "$PORT"
    ;;
  agent)
    # RAG_BACKEND=static: ONNX encoder + precomputed embeddings (same rankings as Chroma,
    # without loading PyTorch), which keeps the service well under Railway's memory limit.
    if [ "${RAG_BACKEND:-chroma}" = "static" ]; then
      python -m agent.rag.ingest --static
    else
      python -m agent.rag.ingest
    fi
    exec python scripts/railway_serve.py agent.main:app "$PORT"
    ;;
  *)
    echo "Unknown SERVICE_ROLE '${SERVICE_ROLE}' (expected 'mocks' or 'agent')" >&2
    exit 1
    ;;
esac
