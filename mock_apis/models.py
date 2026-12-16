"""API models for the mock service. Domain models are shared with the agent (agent.domain)."""

from __future__ import annotations

from pydantic import BaseModel

from agent.domain import (  # noqa: F401  (re-exported)
    Carrier,
    Disruption,
    Incident,
    IncidentCreate,
    Order,
    Shipment,
    ShipmentView,
    TrackingEvent,
    Warehouse,
)


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class EventsResponse(BaseModel):
    tracking_id: str
    events: list[TrackingEvent]


class ApiError(Exception):
    """Raised by routers; rendered as {"error": {"code", "message"}}."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
