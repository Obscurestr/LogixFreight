"""Delay tools: run the deterministic delay engine over API data."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import BaseModel, Field

from agent.delay.engine import DelayAssessment, assess
from agent.domain import Carrier, Order, ShipmentView, TrackingEvent, Warehouse
from agent.formatting import jsonable
from agent.tools.common import api_error, invalid_tracking_id, normalize_id
from agent.tools.disruptions import fetch_active_disruptions
from agent.tools.registry import Tool, ToolContext
from agent.tools.shipments import fetch_shipment

SEVERITY_RANK = {"NONE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
PAGE_SIZE = 50


class CheckDelayInput(BaseModel):
    tracking_id: str = Field(description="Shipment tracking ID: 'LG' followed by 8 digits.")


class FindDelayedInput(BaseModel):
    carrier_id: str | None = Field(default=None, description="Only shipments of this carrier.")
    destination: str | None = Field(
        default=None, description="Only shipments to this destination city, e.g. 'Nis'."
    )
    min_severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = Field(
        default="LOW", description="Minimum severity to include. LOW also includes at-risk shipments."
    )


def assessment_out(a: DelayAssessment, ctx: ToolContext) -> dict[str, Any]:
    out: dict[str, Any] = jsonable(
        {
            "is_delayed": a.is_delayed,
            "at_risk": a.at_risk,
            "severity": a.severity,
            "delay_hours": a.delay_hours,
            "reasons": [r.model_dump() for r in a.reasons],
            "recommended_action": a.recommended_action,
        },
        ctx.tz,
    )
    return out


async def check_delay(args: CheckDelayInput, ctx: ToolContext) -> dict[str, Any]:
    tid = normalize_id(args.tracking_id)
    if (err := invalid_tracking_id(tid)) is not None:
        return err
    shipment = await fetch_shipment(tid, ctx)
    if isinstance(shipment, dict):
        return shipment

    events_r, carrier_r, warehouses_r, order_r, disruptions = await asyncio.gather(
        ctx.api.get(f"/v1/shipments/{tid}/events"),
        ctx.api.get(f"/v1/carriers/{shipment.carrier_id}"),
        ctx.api.get("/v1/warehouses"),
        ctx.api.get(f"/v1/orders/{shipment.order_id}"),
        fetch_active_disruptions(ctx),
    )
    gaps: list[str] = []
    if events_r.ok:
        events = [TrackingEvent.model_validate(e) for e in events_r.data["events"]]
    else:
        events = [shipment.latest_event] if shipment.latest_event else []
        gaps.append("tracking history (only the latest event was used)")
    carrier = Carrier.model_validate(carrier_r.data) if carrier_r.ok else None
    if carrier is None:
        gaps.append("carrier status")
    warehouses = [Warehouse.model_validate(w) for w in warehouses_r.data] if warehouses_r.ok else []
    if not warehouses_r.ok:
        gaps.append("hub congestion")
    order = Order.model_validate(order_r.data) if order_r.ok else None
    if order is None:
        gaps.append("customer tier")
    if isinstance(disruptions, dict):
        disruptions = []
        gaps.append("active disruptions")

    result = assess(shipment, events, carrier, disruptions, warehouses, order, ctx.now())
    out: dict[str, Any] = jsonable(
        {
            "tracking_id": tid,
            "status": shipment.status,
            "service_level": shipment.service_level,
            "priority": shipment.priority,
            "customer_tier": order.customer_tier if order else None,
            "promised_delivery": shipment.promised_delivery,
            "current_eta": shipment.current_eta,
        },
        ctx.tz,
    )
    out.update(assessment_out(result, ctx))
    if gaps:
        out["data_not_verified"] = gaps
    return out


async def _all_shipments(ctx: ToolContext, args: FindDelayedInput) -> list[ShipmentView] | dict[str, Any]:
    rows: list[ShipmentView] = []
    offset = 0
    while True:
        params = {
            "carrier_id": args.carrier_id,
            "destination": args.destination,
            "limit": PAGE_SIZE,
            "offset": offset,
        }
        result = await ctx.api.get("/v1/shipments", params=params)
        if not result.ok:
            return api_error(result)
        rows.extend(ShipmentView.model_validate(i) for i in result.data["items"])
        offset += PAGE_SIZE
        if offset >= result.data["total"]:
            return rows


async def find_delayed_shipments(args: FindDelayedInput, ctx: ToolContext) -> dict[str, Any]:
    shipments, carriers_r, warehouses_r, disruptions = await asyncio.gather(
        _all_shipments(ctx, args),
        ctx.api.get("/v1/carriers"),
        ctx.api.get("/v1/warehouses"),
        fetch_active_disruptions(ctx),
    )
    if isinstance(shipments, dict):
        return shipments
    for r in (carriers_r, warehouses_r):
        if not r.ok:
            return api_error(r)
    if isinstance(disruptions, dict):
        return disruptions
    carriers = {c.carrier_id: c for c in (Carrier.model_validate(x) for x in carriers_r.data)}
    warehouses = [Warehouse.model_validate(w) for w in warehouses_r.data]
    now = ctx.now()

    def run(s: ShipmentView, order: Order | None) -> DelayAssessment:
        events = [s.latest_event] if s.latest_event else []
        return assess(s, events, carriers.get(s.carrier_id), disruptions, warehouses, order, now)

    assessed = {s.tracking_id: (s, run(s, None)) for s in shipments}
    # Customer tier can only raise HIGH to CRITICAL, so orders are fetched only for HIGH results.
    high = [s for s, a in assessed.values() if a.severity == "HIGH"]
    orders = await asyncio.gather(*(ctx.api.get(f"/v1/orders/{s.order_id}") for s in high))
    for s, order_r in zip(high, orders, strict=True):
        if order_r.ok:
            assessed[s.tracking_id] = (s, run(s, Order.model_validate(order_r.data)))

    threshold = SEVERITY_RANK[args.min_severity]
    hits = [(s, a) for s, a in assessed.values() if SEVERITY_RANK[a.severity] >= threshold]
    hits.sort(key=lambda sa: (-SEVERITY_RANK[sa[1].severity], -sa[1].delay_hours, sa[0].tracking_id))

    def row(s: ShipmentView, a: DelayAssessment) -> dict[str, Any]:
        out: dict[str, Any] = jsonable(
            {
                "tracking_id": s.tracking_id,
                "destination": s.destination,
                "carrier_id": s.carrier_id,
                "status": s.status,
                "severity": a.severity,
                "delay_hours": a.delay_hours,
                "reason_codes": sorted({r.code for r in a.reasons}),
                "promised_delivery": s.promised_delivery,
                "current_eta": s.current_eta,
            },
            ctx.tz,
        )
        return out

    delayed = [row(s, a) for s, a in hits if a.is_delayed]
    at_risk = [row(s, a) for s, a in hits if a.at_risk]
    return {
        "filters": args.model_dump(exclude_none=True),
        "scanned": len(shipments),
        "delayed_count": len(delayed),
        "at_risk_count": len(at_risk),
        "delayed": delayed,
        "at_risk": at_risk,
        "note": "Sorted by severity, then delay. Based on each shipment's latest scan.",
    }


TOOLS = [
    Tool(
        name="check_delay",
        description=(
            "Run the deterministic delay engine on one shipment. Returns whether it is delayed or at risk, "
            "severity (NONE/LOW/MEDIUM/HIGH/CRITICAL), delay hours, the reasons with evidence (e.g. "
            "ETA_PAST_SLA, STALE_TRACKING, DISRUPTION_ON_ROUTE) and the recommended action. Use for 'Is "
            "LG10000017 delayed, and why?'. Never explain a delay without calling this tool."
        ),
        input_model=CheckDelayInput,
        handler=check_delay,
    ),
    Tool(
        name="find_delayed_shipments",
        description=(
            "Scan all shipments (optionally by carrier or destination) with the delay engine and return the "
            "delayed ones and the at-risk ones, sorted by severity. Use for 'Which shipments to Nis are "
            "currently late?' or to find shipments affected by congested hubs or disruptions."
        ),
        input_model=FindDelayedInput,
        handler=find_delayed_shipments,
    ),
]
