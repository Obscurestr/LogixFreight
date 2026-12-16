"""Tool behaviour: respx-mocked HTTP for error paths, in-process mock API for data paths."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from agent.clients.mock_api import MockApiClient
from agent.config import Settings
from agent.memory import Conversation
from agent.tools import ToolContext, build_registry
from mock_apis.chaos import ChaosConfig

BASE = "http://api"
registry = build_registry()


@pytest.fixture
async def respx_ctx(settings: Settings) -> AsyncIterator[ToolContext]:
    api = MockApiClient(BASE, backoff_s=0.0)
    yield ToolContext(api=api, settings=settings, role="operator", conversation=Conversation("c"))
    await api.aclose()


SHIPMENT = {
    "tracking_id": "LG10000042",
    "order_id": "ORD-000110",
    "carrier_id": "eurolink",
    "service_level": "EXPRESS",
    "origin": "Novi Sad",
    "destination": "Nis",
    "route": ["Novi Sad", "Belgrade", "Nis"],
    "created_at": "2026-12-14T10:00:00Z",
    "promised_delivery": "2026-12-19T14:00:00Z",
    "current_eta": "2026-12-19T12:30:00Z",
    "status": "AT_HUB",
    "priority": "NORMAL",
    "latest_event": {
        "timestamp": "2026-12-16T09:00:00Z",
        "location": "Belgrade HUB",
        "status": "AT_HUB",
        "description": "Arrived at Belgrade HUB",
        "exception_code": None,
    },
}


# --- respx: success / 404 / 503 / invalid ID ----------------------------------------------------


@respx.mock
async def test_get_shipment_status_success(respx_ctx: ToolContext) -> None:
    respx.get(f"{BASE}/v1/shipments/LG10000042").respond(200, json=SHIPMENT)
    out = await registry.execute("get_shipment_status", {"tracking_id": "lg10000042 "}, respx_ctx)
    assert out.ok
    assert out.output["status"] == "AT_HUB"
    # dates are formatted in APP_TIMEZONE (Europe/Belgrade = UTC+1 in December)
    assert out.output["current_eta"] == "Dec 19, 2026 13:30"
    assert out.output["latest_event"]["location"] == "Belgrade HUB"
    assert "exception_code" not in out.output["latest_event"]


@respx.mock
async def test_get_shipment_status_404(respx_ctx: ToolContext) -> None:
    respx.get(f"{BASE}/v1/shipments/LG99999999").respond(
        404, json={"error": {"code": "SHIPMENT_NOT_FOUND", "message": "not found"}}
    )
    out = await registry.execute("get_shipment_status", {"tracking_id": "LG99999999"}, respx_ctx)
    assert not out.ok and out.output["error"] == "SHIPMENT_NOT_FOUND"


@respx.mock
async def test_503_retry_then_success(respx_ctx: ToolContext) -> None:
    route = respx.get(f"{BASE}/v1/shipments/LG10000042").mock(
        side_effect=[httpx.Response(503), httpx.Response(503), httpx.Response(200, json=SHIPMENT)]
    )
    out = await registry.execute("get_shipment_status", {"tracking_id": "LG10000042"}, respx_ctx)
    assert out.ok and route.call_count == 3


@respx.mock
async def test_503_retry_then_upstream_unavailable(respx_ctx: ToolContext) -> None:
    route = respx.get(f"{BASE}/v1/shipments/LG10000042").respond(503)
    out = await registry.execute("get_shipment_status", {"tracking_id": "LG10000042"}, respx_ctx)
    assert out.output["error"] == "UPSTREAM_UNAVAILABLE"
    assert route.call_count == 3


@respx.mock
@pytest.mark.parametrize(
    ("tool", "args", "code"),
    [
        ("get_shipment_status", {"tracking_id": "LG123"}, "INVALID_TRACKING_ID"),
        ("get_tracking_history", {"tracking_id": "12345678"}, "INVALID_TRACKING_ID"),
        ("check_delay", {"tracking_id": "LG1234567X"}, "INVALID_TRACKING_ID"),
        ("get_order", {"order_id": "123"}, "INVALID_ORDER_ID"),
    ],
)
async def test_invalid_ids_make_no_http_call(
    respx_ctx: ToolContext, tool: str, args: dict, code: str
) -> None:
    out = await registry.execute(tool, args, respx_ctx)
    assert out.output["error"] == code and "hint" in out.output
    assert respx.calls.call_count == 0


# --- registry ---------------------------------------------------------------------------------------


async def test_unknown_tool_and_invalid_input(respx_ctx: ToolContext) -> None:
    assert (await registry.execute("nope", {}, respx_ctx)).output["error"] == "UNKNOWN_TOOL"
    out = await registry.execute("search_shipments", {"limit": 500}, respx_ctx)
    assert out.output["error"] == "INVALID_INPUT"


def test_definitions_by_role() -> None:
    viewer = {d["name"] for d in registry.definitions("viewer")}
    operator = {d["name"] for d in registry.definitions("operator")}
    assert "create_incident" not in viewer
    assert operator - viewer == {"create_incident"}
    assert "search_knowledge_base" not in {
        d["name"] for d in registry.definitions("viewer", has_retriever=False)
    }
    for d in registry.definitions("operator"):
        assert d["description"] and d["input_schema"]["type"] == "object"
        json.dumps(d)


async def test_handler_exception_is_contained(
    respx_ctx: ToolContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(*_: object) -> dict:
        raise RuntimeError("secret internals")

    monkeypatch.setattr(respx_ctx.api, "get", boom)
    out = await registry.execute("get_carrier_status", {}, respx_ctx)
    assert out.output == {"error": "INTERNAL_ERROR", "message": "The tool failed unexpectedly."}


async def test_parallel_execution(tool_ctx: ToolContext, monkeypatch: pytest.MonkeyPatch) -> None:
    original = tool_ctx.api.get
    in_flight = 0
    peak = 0

    async def slow_get(*a: object, **kw: object):  # type: ignore[no-untyped-def]
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.05)
        in_flight -= 1
        return await original(*a, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(tool_ctx.api, "get", slow_get)
    outs = await registry.execute_many(
        [
            ("get_carrier_status", {}, "t1"),
            ("get_active_disruptions", {}, "t2"),
            ("get_warehouse_status", {}, "t3"),
        ],
        tool_ctx,
    )
    assert [o.tool_use_id for o in outs] == ["t1", "t2", "t3"]
    assert all(o.ok for o in outs)
    assert peak == 3


# --- write guard --------------------------------------------------------------------------------------

INCIDENT = {"tracking_id": "LG10000017", "reason": "SLA breached", "severity": "HIGH", "summary": "Late 36h"}


async def test_create_incident_viewer_denied(tool_ctx: ToolContext) -> None:
    tool_ctx.role = "viewer"
    out = await registry.execute("create_incident", INCIDENT, tool_ctx)
    assert out.output["error"] == "PERMISSION_DENIED"
    assert tool_ctx.conversation and tool_ctx.conversation.pending_confirmation is None


async def test_create_incident_requires_confirmation(tool_ctx: ToolContext) -> None:
    conv = tool_ctx.conversation
    assert conv is not None
    first = await registry.execute("create_incident", INCIDENT, tool_ctx)
    assert first.output["status"] == "CONFIRMATION_REQUIRED" and first.output["executed"] is False
    # calling again in the same turn still does not execute
    again = await registry.execute("create_incident", INCIDENT, tool_ctx)
    assert again.output["status"] == "CONFIRMATION_REQUIRED"
    conv.begin_user_turn("yes")
    # a different tracking id does not use the confirmation
    other = await registry.execute("create_incident", {**INCIDENT, "tracking_id": "LG10000023"}, tool_ctx)
    assert other.output["status"] == "CONFIRMATION_REQUIRED"


async def test_create_incident_after_confirmation(tool_ctx: ToolContext) -> None:
    conv = tool_ctx.conversation
    assert conv is not None
    await registry.execute("create_incident", INCIDENT, tool_ctx)
    conv.begin_user_turn("Yes, go ahead")
    # the LLM tries to change the summary: the confirmed proposal is what gets executed
    out = await registry.execute("create_incident", {**INCIDENT, "summary": "changed"}, tool_ctx)
    assert out.output["executed"] is True and out.output["incident_id"].startswith("INC-")
    assert conv.pending_confirmation is None
    listed = await tool_ctx.api.get("/v1/incidents")
    assert listed.data[0]["summary"] == "Late 36h"


async def test_confirmation_rejected_by_other_message(tool_ctx: ToolContext) -> None:
    conv = tool_ctx.conversation
    assert conv is not None
    await registry.execute("create_incident", INCIDENT, tool_ctx)
    conv.begin_user_turn("Actually, what's the status of LG10000042?")
    assert conv.pending_confirmation is None
    out = await registry.execute("create_incident", INCIDENT, tool_ctx)
    assert out.output["status"] == "CONFIRMATION_REQUIRED"


async def test_ui_confirm_button(tool_ctx: ToolContext) -> None:
    conv = tool_ctx.conversation
    assert conv is not None
    await registry.execute("create_incident", INCIDENT, tool_ctx)
    conv.begin_user_turn("Confirmed via button", confirm=True)
    assert (await registry.execute("create_incident", INCIDENT, tool_ctx)).output["executed"] is True


async def test_confirmation_expires_after_one_turn(tool_ctx: ToolContext) -> None:
    conv = tool_ctx.conversation
    assert conv is not None
    await registry.execute("create_incident", INCIDENT, tool_ctx)
    conv.begin_user_turn("yes")
    conv.begin_user_turn("yes")  # confirmed but never executed -> dropped
    assert conv.pending_confirmation is None


async def test_create_incident_without_conversation(tool_ctx: ToolContext) -> None:
    tool_ctx.conversation = None
    out = await registry.execute("create_incident", INCIDENT, tool_ctx)
    assert out.output["error"] == "CONFIRMATION_REQUIRED"


# --- tools against the in-process mock API -------------------------------------------------------


async def test_tracking_history(tool_ctx: ToolContext) -> None:
    out = (await registry.execute("get_tracking_history", {"tracking_id": "LG10000017"}, tool_ctx)).output
    assert out["total_events"] == len(out["events"]) >= 3


async def test_search_shipments(tool_ctx: ToolContext) -> None:
    out = (await registry.execute("search_shipments", {"destination": "Nis", "limit": 5}, tool_ctx)).output
    assert out["returned"] <= 5 and all(i["destination"] == "Nis" for i in out["items"])


async def test_get_order_includes_all_shipments(tool_ctx: ToolContext) -> None:
    out = (await registry.execute("get_order", {"order_id": "ORD-000123"}, tool_ctx)).output
    assert len(out["shipments"]) == 3 and all("status" in s for s in out["shipments"])
    missing = (await registry.execute("get_order", {"order_id": "ORD-999999"}, tool_ctx)).output
    assert missing["error"] == "ORDER_NOT_FOUND"


async def test_check_delay(tool_ctx: ToolContext) -> None:
    out = (await registry.execute("check_delay", {"tracking_id": "LG10000017"}, tool_ctx)).output
    assert out["is_delayed"] is True
    assert {"ETA_PAST_SLA", "SLA_BREACHED"} <= {r["code"] for r in out["reasons"]}
    assert out["recommended_action"]
    assert "data_not_verified" not in out
    platinum = (await registry.execute("check_delay", {"tracking_id": "LG10000023"}, tool_ctx)).output
    assert platinum["severity"] == "CRITICAL" and platinum["customer_tier"] == "PLATINUM"
    nf = (await registry.execute("check_delay", {"tracking_id": "LG99999999"}, tool_ctx)).output
    assert nf["error"] == "SHIPMENT_NOT_FOUND"


async def test_check_delay_reports_data_gaps(tool_ctx: ToolContext, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent.clients.mock_api import ApiResult

    original = tool_ctx.api.get

    async def partial(path: str, params: dict | None = None) -> ApiResult:
        if path.startswith("/v1/shipments/"):
            return await original(path, params)
        return ApiResult(status=503, error_code="UPSTREAM_UNAVAILABLE")

    monkeypatch.setattr(tool_ctx.api, "get", partial)
    out = (await registry.execute("check_delay", {"tracking_id": "LG10000017"}, tool_ctx)).output
    assert set(out["data_not_verified"]) == {
        "carrier status",
        "hub congestion",
        "customer tier",
        "active disruptions",
    }
    assert out["is_delayed"] is True


async def test_find_delayed_shipments(tool_ctx: ToolContext) -> None:
    out = (await registry.execute("find_delayed_shipments", {}, tool_ctx)).output
    assert out["scanned"] == 60
    assert out["delayed_count"] == 13  # 8 late + 5 exceptions
    assert out["at_risk_count"] == 9  # 4 at risk + 5 stuck
    ranks = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
    sev = [ranks[r["severity"]] for r in out["delayed"]]
    assert sev == sorted(sev, reverse=True)
    nis = (await registry.execute("find_delayed_shipments", {"destination": "Nis"}, tool_ctx)).output
    assert nis["delayed_count"] >= 3 and all(r["destination"] == "Nis" for r in nis["delayed"])
    assert "LG10000017" in {r["tracking_id"] for r in nis["delayed"]}
    high = (await registry.execute("find_delayed_shipments", {"min_severity": "HIGH"}, tool_ctx)).output
    assert high["at_risk_count"] == 0 and all(r["severity"] in ("HIGH", "CRITICAL") for r in high["delayed"])
    assert "LG10000023" in {r["tracking_id"] for r in high["delayed"] if r["severity"] == "CRITICAL"}


async def test_carriers_disruptions_warehouses(tool_ctx: ToolContext) -> None:
    carriers = (await registry.execute("get_carrier_status", {}, tool_ctx)).output["carriers"]
    assert len(carriers) == 5
    one = (await registry.execute("get_carrier_status", {"carrier_id": "BalkanLine"}, tool_ctx)).output
    assert one["carriers"][0]["status"] == "DEGRADED"
    nf = (await registry.execute("get_carrier_status", {"carrier_id": "x"}, tool_ctx)).output
    assert nf["error"] == "CARRIER_NOT_FOUND"
    dis = (await registry.execute("get_active_disruptions", {}, tool_ctx)).output
    assert dis["count"] == 4
    hubs = (await registry.execute("get_warehouse_status", {}, tool_ctx)).output["hubs"]
    assert [h["warehouse_id"] for h in hubs if h["congested"]] == ["WH-BUD"]
    one_hub = (await registry.execute("get_warehouse_status", {"warehouse_id": "wh-bud"}, tool_ctx)).output
    assert one_hub["hubs"][0]["congested"] is True
    assert (await registry.execute("get_warehouse_status", {"warehouse_id": "WH-X"}, tool_ctx)).output[
        "error"
    ]


async def test_knowledge_tool_without_retriever(tool_ctx: ToolContext) -> None:
    out = (await registry.execute("search_knowledge_base", {"query": "SLA"}, tool_ctx)).output
    assert out["error"] == "KNOWLEDGE_BASE_UNAVAILABLE"


@pytest.mark.parametrize("chaos", [ChaosConfig(failure_rate=1.0)])
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("get_shipment_status", {"tracking_id": "LG10000042"}),
        ("get_tracking_history", {"tracking_id": "LG10000042"}),
        ("search_shipments", {}),
        ("get_order", {"order_id": "ORD-000123"}),
        ("check_delay", {"tracking_id": "LG10000042"}),
        ("find_delayed_shipments", {}),
        ("get_carrier_status", {}),
        ("get_carrier_status", {"carrier_id": "swiftpost"}),
        ("get_active_disruptions", {}),
        ("get_warehouse_status", {}),
        ("get_warehouse_status", {"warehouse_id": "WH-BUD"}),
    ],
)
async def test_all_tools_report_upstream_unavailable(tool_ctx: ToolContext, tool: str, args: dict) -> None:
    out = (await registry.execute(tool, args, tool_ctx)).output
    assert out["error"] == "UPSTREAM_UNAVAILABLE"
