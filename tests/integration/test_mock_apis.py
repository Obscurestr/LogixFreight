from __future__ import annotations

import httpx
import pytest

from mock_apis.chaos import ChaosConfig


def assert_error(resp: httpx.Response, status: int, code: str) -> None:
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert body["error"]["code"] == code
    assert body["error"]["message"]


async def test_health(mock_api: httpx.AsyncClient) -> None:
    resp = await mock_api.get("/health")
    assert resp.status_code == 200
    assert resp.json()["shipments"] == 60


async def test_get_shipment_returns_latest_event_only(mock_api: httpx.AsyncClient) -> None:
    resp = await mock_api.get("/v1/shipments/LG10000042")
    assert resp.status_code == 200
    body = resp.json()
    assert body["tracking_id"] == "LG10000042"
    assert "events" not in body
    assert body["latest_event"]["status"] == body["status"]


async def test_get_shipment_not_found(mock_api: httpx.AsyncClient) -> None:
    assert_error(await mock_api.get("/v1/shipments/LG99999999"), 404, "SHIPMENT_NOT_FOUND")


async def test_get_shipment_invalid_id(mock_api: httpx.AsyncClient) -> None:
    assert_error(await mock_api.get("/v1/shipments/LG123"), 422, "INVALID_TRACKING_ID")


async def test_get_events(mock_api: httpx.AsyncClient) -> None:
    resp = await mock_api.get("/v1/shipments/LG10000017/events")
    assert resp.status_code == 200
    events = resp.json()["events"]
    assert len(events) >= 3
    timestamps = [e["timestamp"] for e in events]
    assert timestamps == sorted(timestamps)


async def test_get_events_errors(mock_api: httpx.AsyncClient) -> None:
    assert_error(await mock_api.get("/v1/shipments/LG99999999/events"), 404, "SHIPMENT_NOT_FOUND")
    assert_error(await mock_api.get("/v1/shipments/XX/events"), 422, "INVALID_TRACKING_ID")


async def test_search_pagination(mock_api: httpx.AsyncClient) -> None:
    first = (await mock_api.get("/v1/shipments", params={"limit": 50})).json()
    assert first["total"] == 60 and len(first["items"]) == 50
    second = (await mock_api.get("/v1/shipments", params={"limit": 50, "offset": 50})).json()
    assert len(second["items"]) == 10
    ids = {s["tracking_id"] for s in first["items"] + second["items"]}
    assert len(ids) == 60


async def test_search_filters(mock_api: httpx.AsyncClient) -> None:
    resp = await mock_api.get("/v1/shipments", params={"destination": "nis", "status": "AT_HUB"})
    items = resp.json()["items"]
    assert items and all(s["destination"] == "Nis" and s["status"] == "AT_HUB" for s in items)
    resp = await mock_api.get("/v1/shipments", params={"carrier_id": "balkanline", "priority": "NORMAL"})
    assert all(s["carrier_id"] == "balkanline" for s in resp.json()["items"])


async def test_search_validation(mock_api: httpx.AsyncClient) -> None:
    assert_error(await mock_api.get("/v1/shipments", params={"limit": 51}), 422, "VALIDATION_ERROR")
    assert_error(await mock_api.get("/v1/shipments", params={"status": "LOST"}), 422, "VALIDATION_ERROR")


async def test_carriers(mock_api: httpx.AsyncClient) -> None:
    carriers = (await mock_api.get("/v1/carriers")).json()
    assert len(carriers) == 5
    one = (await mock_api.get("/v1/carriers/balkanline")).json()
    assert one["status"] == "DEGRADED"
    assert_error(await mock_api.get("/v1/carriers/nope"), 404, "CARRIER_NOT_FOUND")


async def test_disruptions_filters(mock_api: httpx.AsyncClient) -> None:
    all_rows = (await mock_api.get("/v1/disruptions")).json()
    active = (await mock_api.get("/v1/disruptions", params={"active": "true"})).json()
    assert len(all_rows) == 5 and len(active) == 4
    sub = (await mock_api.get("/v1/disruptions", params={"active": "true", "location": "subotica"})).json()
    assert [d["type"] for d in sub] == ["WEATHER"]
    car = (await mock_api.get("/v1/disruptions", params={"carrier_id": "balkanline"})).json()
    assert [d["type"] for d in car] == ["STRIKE"]


async def test_orders(mock_api: httpx.AsyncClient) -> None:
    order = (await mock_api.get("/v1/orders/ORD-000123")).json()
    assert len(order["tracking_ids"]) == 3
    assert_error(await mock_api.get("/v1/orders/ORD-999999"), 404, "ORDER_NOT_FOUND")
    assert_error(await mock_api.get("/v1/orders/123"), 422, "INVALID_ORDER_ID")


async def test_warehouses(mock_api: httpx.AsyncClient) -> None:
    rows = (await mock_api.get("/v1/warehouses")).json()
    assert len(rows) == 4
    assert any(w["capacity_utilization"] > 0.9 for w in rows)
    assert (await mock_api.get("/v1/warehouses/WH-BUD")).json()["location"] == "Budapest"
    assert_error(await mock_api.get("/v1/warehouses/WH-XXX"), 404, "WAREHOUSE_NOT_FOUND")


async def test_incidents_create_and_list(mock_api: httpx.AsyncClient) -> None:
    payload = {"tracking_id": "LG10000017", "reason": "SLA breached", "severity": "HIGH", "summary": "Late"}
    resp = await mock_api.post("/v1/incidents", json=payload)
    assert resp.status_code == 201
    incident = resp.json()
    assert incident["incident_id"].startswith("INC-") and incident["status"] == "OPEN"
    listed = (await mock_api.get("/v1/incidents")).json()
    assert [i["incident_id"] for i in listed] == [incident["incident_id"]]


async def test_incidents_errors(mock_api: httpx.AsyncClient) -> None:
    bad = {"tracking_id": "LG99999999", "reason": "x", "severity": "HIGH", "summary": "y"}
    assert_error(await mock_api.post("/v1/incidents", json=bad), 404, "SHIPMENT_NOT_FOUND")
    bad_sev = {"tracking_id": "LG10000017", "reason": "x", "severity": "URGENT", "summary": "y"}
    assert_error(await mock_api.post("/v1/incidents", json=bad_sev), 422, "VALIDATION_ERROR")


async def test_unknown_route(mock_api: httpx.AsyncClient) -> None:
    assert_error(await mock_api.get("/v2/nothing"), 404, "NOT_FOUND")


@pytest.mark.parametrize("chaos", [ChaosConfig(failure_rate=1.0)])
async def test_chaos_failure_returns_503(mock_api: httpx.AsyncClient) -> None:
    assert_error(await mock_api.get("/v1/shipments/LG10000042"), 503, "UPSTREAM_UNAVAILABLE")
    # health and docs are exempt from chaos
    assert (await mock_api.get("/health")).status_code == 200


@pytest.mark.parametrize("chaos", [ChaosConfig(latency_ms=5)])
async def test_chaos_latency_still_succeeds(mock_api: httpx.AsyncClient) -> None:
    assert (await mock_api.get("/v1/carriers")).status_code == 200


async def test_openapi_lists_all_endpoints(mock_api: httpx.AsyncClient) -> None:
    paths = set((await mock_api.get("/openapi.json")).json()["paths"])
    expected = {
        "/v1/shipments",
        "/v1/shipments/{tracking_id}",
        "/v1/shipments/{tracking_id}/events",
        "/v1/carriers",
        "/v1/carriers/{carrier_id}",
        "/v1/disruptions",
        "/v1/orders/{order_id}",
        "/v1/warehouses",
        "/v1/warehouses/{warehouse_id}",
        "/v1/incidents",
        "/health",
    }
    assert expected <= paths
