"""Shipment tools: status, tracking history, search."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agent.domain import Priority, ShipmentStatus, ShipmentView, TrackingEvent
from agent.formatting import jsonable
from agent.tools.common import api_error, event_out, invalid_tracking_id, normalize_id, shipment_summary
from agent.tools.registry import Tool, ToolContext

MAX_HISTORY_EVENTS = 20


class TrackingIdInput(BaseModel):
    tracking_id: str = Field(description="Shipment tracking ID: 'LG' followed by 8 digits, e.g. LG10000042.")


class SearchShipmentsInput(BaseModel):
    status: ShipmentStatus | None = Field(default=None, description="Filter by current status.")
    carrier_id: str | None = Field(default=None, description="Filter by carrier ID, e.g. 'balkanline'.")
    destination: str | None = Field(default=None, description="Filter by destination city, e.g. 'Nis'.")
    priority: Priority | None = Field(default=None, description="Filter by shipment priority.")
    limit: int = Field(default=20, ge=1, le=50, description="Page size (max 50).")
    offset: int = Field(default=0, ge=0, description="Pagination offset.")


async def fetch_shipment(tracking_id: str, ctx: ToolContext) -> ShipmentView | dict[str, Any]:
    """Validated fetch: returns the shipment, or a structured error dict for the LLM."""
    tid = normalize_id(tracking_id)
    if (err := invalid_tracking_id(tid)) is not None:
        return err
    result = await ctx.api.get(f"/v1/shipments/{tid}")
    if not result.ok:
        return api_error(result, tracking_id=tid)
    return ShipmentView.model_validate(result.data)


async def get_shipment_status(args: TrackingIdInput, ctx: ToolContext) -> dict[str, Any]:
    shipment = await fetch_shipment(args.tracking_id, ctx)
    if isinstance(shipment, dict):
        return shipment
    out: dict[str, Any] = jsonable(
        {
            "tracking_id": shipment.tracking_id,
            "order_id": shipment.order_id,
            "status": shipment.status,
            "service_level": shipment.service_level,
            "priority": shipment.priority,
            "carrier_id": shipment.carrier_id,
            "origin": shipment.origin,
            "destination": shipment.destination,
            "route": shipment.route,
            "promised_delivery": shipment.promised_delivery,
            "current_eta": shipment.current_eta,
            "latest_event": event_out(shipment.latest_event, ctx),
        },
        ctx.tz,
    )
    return out


async def get_tracking_history(args: TrackingIdInput, ctx: ToolContext) -> dict[str, Any]:
    tid = normalize_id(args.tracking_id)
    if (err := invalid_tracking_id(tid)) is not None:
        return err
    result = await ctx.api.get(f"/v1/shipments/{tid}/events")
    if not result.ok:
        return api_error(result, tracking_id=tid)
    events = [TrackingEvent.model_validate(e) for e in result.data["events"]]
    events.sort(key=lambda e: e.timestamp)
    shown = events[-MAX_HISTORY_EVENTS:]
    return {
        "tracking_id": tid,
        "total_events": len(events),
        "events": [event_out(e, ctx) for e in shown],
    }


async def search_shipments(args: SearchShipmentsInput, ctx: ToolContext) -> dict[str, Any]:
    result = await ctx.api.get("/v1/shipments", params=args.model_dump())
    if not result.ok:
        return api_error(result)
    items = [ShipmentView.model_validate(i) for i in result.data["items"]]
    return {
        "total": result.data["total"],
        "offset": args.offset,
        "returned": len(items),
        "items": [shipment_summary(s, ctx) for s in items],
    }


TOOLS = [
    Tool(
        name="get_shipment_status",
        description=(
            "Get the current status of one shipment: status, latest tracking event, carrier ETA and the "
            "promised (SLA) delivery date. Use for questions like 'Where is shipment LG10000042?'. "
            "Requires an exact tracking ID (LG + 8 digits)."
        ),
        input_model=TrackingIdInput,
        handler=get_shipment_status,
    ),
    Tool(
        name="get_tracking_history",
        description=(
            "Get the tracking event history of one shipment (latest 20 events, oldest first). Use when the "
            "user asks about the journey so far, e.g. 'Show me the scans for LG10000017'."
        ),
        input_model=TrackingIdInput,
        handler=get_tracking_history,
    ),
    Tool(
        name="search_shipments",
        description=(
            "Search shipments by status, carrier, destination city or priority, with pagination (max 50 per "
            "page). Returns summaries. Use for lists, e.g. 'Which shipments are going to Zagreb?'. To find "
            "late or at-risk shipments use find_delayed_shipments instead."
        ),
        input_model=SearchShipmentsInput,
        handler=search_shipments,
    ),
]
