"""Helpers shared by the tools: ID validation, API error mapping, compact output."""

from __future__ import annotations

import re
from typing import Any

from agent.clients.mock_api import UPSTREAM_UNAVAILABLE, ApiResult
from agent.domain import ORDER_ID_PATTERN, TRACKING_ID_PATTERN, ShipmentView, TrackingEvent
from agent.formatting import jsonable
from agent.tools.registry import ToolContext


def normalize_id(value: str) -> str:
    return value.strip().upper()


def invalid_tracking_id(value: str) -> dict[str, Any] | None:
    if re.match(TRACKING_ID_PATTERN, value):
        return None
    return {
        "error": "INVALID_TRACKING_ID",
        "hint": "Format is LG followed by 8 digits, e.g. LG10000042",
        "received": value,
    }


def invalid_order_id(value: str) -> dict[str, Any] | None:
    if re.match(ORDER_ID_PATTERN, value):
        return None
    return {
        "error": "INVALID_ORDER_ID",
        "hint": "Format is ORD- followed by 6 digits, e.g. ORD-000123",
        "received": value,
    }


def api_error(result: ApiResult, **context: Any) -> dict[str, Any]:
    if result.error_code == UPSTREAM_UNAVAILABLE:
        return {
            "error": UPSTREAM_UNAVAILABLE,
            "message": "The logistics system is unavailable after retries. Data could not be verified.",
        }
    return {"error": result.error_code or "API_ERROR", "message": result.error_message or "", **context}


def event_out(event: TrackingEvent | None, ctx: ToolContext) -> dict[str, Any] | None:
    if event is None:
        return None
    out: dict[str, Any] = jsonable(
        {
            "time": event.timestamp,
            "location": event.location,
            "status": event.status,
            "description": event.description,
            "exception_code": event.exception_code,
        },
        ctx.tz,
    )
    return out


def shipment_summary(s: ShipmentView, ctx: ToolContext) -> dict[str, Any]:
    out: dict[str, Any] = jsonable(
        {
            "tracking_id": s.tracking_id,
            "status": s.status,
            "destination": s.destination,
            "carrier_id": s.carrier_id,
            "priority": s.priority,
            "promised_delivery": s.promised_delivery,
            "current_eta": s.current_eta,
            "latest_location": s.latest_event.location if s.latest_event else None,
        },
        ctx.tz,
    )
    return out
