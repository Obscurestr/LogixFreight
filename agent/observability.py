"""Structured JSON logging (structlog) and per-conversation JSONL traces."""

from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(format="%(message)s", level=level.upper())
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.dict_tracebacks,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level.upper())),
        cache_logger_on_first_use=True,
    )


class Tracer:
    """Appends one JSON object per line to `<traces_dir>/<conversation_id>.jsonl`."""

    def __init__(self, traces_dir: Path | None) -> None:
        self.traces_dir = traces_dir
        self._lock = threading.Lock()
        self._write_failed = False

    def path(self, conversation_id: str) -> Path | None:
        return self.traces_dir / f"{conversation_id}.jsonl" if self.traces_dir else None

    def record(self, conversation_id: str, event: str, **fields: Any) -> None:
        path = self.path(conversation_id)
        if path is None:
            return
        row = {
            "ts": datetime.now(UTC).isoformat(),
            "conversation_id": conversation_id,
            "event": event,
            **fields,
        }
        line = json.dumps(row, default=str, ensure_ascii=False)
        with self._lock:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError as exc:  # e.g. a read-only filesystem: tracing must never break a request
                if not self._write_failed:
                    self._write_failed = True
                    structlog.get_logger(__name__).warning("trace_write_failed", error=str(exc))
