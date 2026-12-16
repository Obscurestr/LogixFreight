from __future__ import annotations

import httpx
import pytest
import respx

from agent.clients.mock_api import UPSTREAM_UNAVAILABLE, MockApiClient

BASE = "http://api"


@pytest.fixture
async def client() -> MockApiClient:
    return MockApiClient(BASE, timeout_s=1, retries=2, backoff_s=0.0)


def err(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": "m"}})


@respx.mock
async def test_success(client: MockApiClient) -> None:
    respx.get(f"{BASE}/v1/carriers").respond(200, json=[{"carrier_id": "x"}])
    result = await client.get("/v1/carriers")
    assert result.ok and result.data == [{"carrier_id": "x"}]


@respx.mock
async def test_404_is_not_retried(client: MockApiClient) -> None:
    route = respx.get(f"{BASE}/v1/shipments/LG99999999").mock(return_value=err(404, "SHIPMENT_NOT_FOUND"))
    result = await client.get("/v1/shipments/LG99999999")
    assert not result.ok and result.error_code == "SHIPMENT_NOT_FOUND" and result.status == 404
    assert route.call_count == 1


@respx.mock
async def test_503_retry_then_success(client: MockApiClient) -> None:
    route = respx.get(f"{BASE}/v1/carriers").mock(
        side_effect=[err(503, UPSTREAM_UNAVAILABLE), httpx.Response(200, json=[])]
    )
    result = await client.get("/v1/carriers")
    assert result.ok and route.call_count == 2


@respx.mock
async def test_503_exhausts_retries(client: MockApiClient) -> None:
    route = respx.get(f"{BASE}/v1/carriers").mock(return_value=httpx.Response(503, text="down"))
    result = await client.get("/v1/carriers")
    assert result.error_code == UPSTREAM_UNAVAILABLE
    assert route.call_count == 3  # 1 attempt + 2 retries


@respx.mock
async def test_timeout_is_retried(client: MockApiClient) -> None:
    route = respx.get(f"{BASE}/v1/carriers").mock(
        side_effect=[httpx.ReadTimeout("slow"), httpx.Response(200, json=[])]
    )
    assert (await client.get("/v1/carriers")).ok
    assert route.call_count == 2


@respx.mock
async def test_timeout_exhausts_retries(client: MockApiClient) -> None:
    respx.get(f"{BASE}/v1/carriers").mock(side_effect=httpx.ConnectTimeout("slow"))
    assert (await client.get("/v1/carriers")).error_code == UPSTREAM_UNAVAILABLE


@respx.mock
async def test_connection_error_not_retried(client: MockApiClient) -> None:
    route = respx.get(f"{BASE}/v1/carriers").mock(side_effect=httpx.ConnectError("refused"))
    assert (await client.get("/v1/carriers")).error_code == UPSTREAM_UNAVAILABLE
    assert route.call_count == 1


@respx.mock
async def test_non_json_error_body(client: MockApiClient) -> None:
    respx.get(f"{BASE}/x").respond(500, text="boom")
    result = await client.get("/x")
    assert result.error_code == "HTTP_500"


@respx.mock
async def test_none_params_dropped_and_post(client: MockApiClient) -> None:
    route = respx.get(f"{BASE}/v1/shipments", params={"status": "AT_HUB"}).respond(200, json={})
    await client.get("/v1/shipments", params={"status": "AT_HUB", "carrier_id": None})
    assert route.called
    respx.post(f"{BASE}/v1/incidents").respond(201, json={"incident_id": "INC-1"})
    assert (await client.post("/v1/incidents", json={"a": 1})).data == {"incident_id": "INC-1"}
