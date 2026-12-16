"""Chaos layer: random latency (MOCK_LATENCY_MS) and random 503 failures (MOCK_FAILURE_RATE)."""

from __future__ import annotations

import asyncio
import os
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import Request, Response
from fastapi.responses import JSONResponse

EXEMPT_PATHS = ("/health", "/docs", "/openapi.json", "/redoc")


@dataclass
class ChaosConfig:
    latency_ms: int = 0
    failure_rate: float = 0.0

    @classmethod
    def from_env(cls) -> ChaosConfig:
        rate = float(os.getenv("MOCK_FAILURE_RATE", "0") or 0)
        return cls(
            latency_ms=int(os.getenv("MOCK_LATENCY_MS", "0") or 0),
            failure_rate=min(max(rate, 0.0), 1.0),
        )


async def chaos_middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    cfg: ChaosConfig = request.app.state.chaos
    if request.url.path.startswith(EXEMPT_PATHS):
        return await call_next(request)
    if cfg.latency_ms > 0:
        await asyncio.sleep(random.uniform(0, cfg.latency_ms) / 1000)
    if cfg.failure_rate > 0 and random.random() < cfg.failure_rate:
        return JSONResponse(
            status_code=503,
            content={"error": {"code": "UPSTREAM_UNAVAILABLE", "message": "Simulated upstream failure."}},
        )
    return await call_next(request)
