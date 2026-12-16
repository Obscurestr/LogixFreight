"""Async HTTP client for the logistics APIs: timeout, retries with exponential backoff (503/timeout only)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx
import structlog

log = structlog.get_logger(__name__)

UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"


@dataclass(frozen=True)
class ApiResult:
    status: int
    data: Any = None
    error_code: str | None = None
    error_message: str | None = None

    @property
    def ok(self) -> bool:
        return self.error_code is None


class MockApiClient:
    def __init__(
        self,
        base_url: str,
        timeout_s: float = 5.0,
        retries: int = 2,
        backoff_s: float = 0.25,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout_s, transport=transport)
        self.retries = retries
        self.backoff_s = backoff_s

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> ApiResult:
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        return await self._request("GET", path, params=clean)

    async def post(self, path: str, json: dict[str, Any]) -> ApiResult:
        return await self._request("POST", path, json=json)

    async def _request(self, method: str, path: str, **kwargs: Any) -> ApiResult:
        attempt = 0
        while True:
            retryable = False
            try:
                resp = await self._client.request(method, path, **kwargs)
            except httpx.TimeoutException:
                retryable = True
                result = ApiResult(
                    status=504, error_code=UPSTREAM_UNAVAILABLE, error_message="Request timed out."
                )
            except httpx.TransportError as exc:
                log.warning("api_transport_error", path=path, error=str(exc))
                return ApiResult(
                    status=503, error_code=UPSTREAM_UNAVAILABLE, error_message="API not reachable."
                )
            else:
                if resp.status_code < 400:
                    return ApiResult(status=resp.status_code, data=resp.json())
                retryable = resp.status_code == 503
                result = self._error(resp)
            if not retryable or attempt >= self.retries:
                if retryable:
                    result = ApiResult(
                        status=result.status,
                        error_code=UPSTREAM_UNAVAILABLE,
                        error_message=result.error_message,
                    )
                return result
            delay = self.backoff_s * (2**attempt)
            attempt += 1
            log.info("api_retry", path=path, attempt=attempt, delay_s=delay)
            await asyncio.sleep(delay)

    @staticmethod
    def _error(resp: httpx.Response) -> ApiResult:
        code, message = f"HTTP_{resp.status_code}", resp.reason_phrase
        try:
            body = resp.json()
            code = body["error"]["code"]
            message = body["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass
        return ApiResult(status=resp.status_code, error_code=code, error_message=message)
