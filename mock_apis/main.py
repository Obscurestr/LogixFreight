"""Simulated logistics REST APIs (port 8001)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from mock_apis.chaos import ChaosConfig, chaos_middleware
from mock_apis.models import ApiError
from mock_apis.routers import carriers, disruptions, incidents, orders, shipments, warehouses
from mock_apis.store import Store


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def create_app(store: Store | None = None, chaos: ChaosConfig | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if getattr(app.state, "store", None) is None:
            app.state.store = Store(Path(os.getenv("SEED_DIR", "data/seed")))
        yield

    app = FastAPI(
        title="Logix Freight - Mock Logistics APIs",
        version="1.0.0",
        description="Simulated carrier/shipment REST APIs used by the logistics agent.",
        lifespan=lifespan,
    )
    app.state.store = store
    app.state.chaos = chaos or ChaosConfig.from_env()
    app.middleware("http")(chaos_middleware)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _error(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", []))
        return _error(422, "VALIDATION_ERROR", f"{where}: {first.get('msg', 'invalid request')}")

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
        return _error(exc.status_code, code, str(exc.detail))

    for r in (shipments, carriers, warehouses, disruptions, orders, incidents):
        app.include_router(r.router)

    @app.get("/health", tags=["meta"])
    def health() -> dict[str, object]:
        st: Store | None = app.state.store
        return {"status": "ok", "shipments": len(st.shipments) if st else 0}

    return app


app = create_app()
