from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from agent.domain import Priority, Shipment, ShipmentStatus, ShipmentView
from mock_apis.deps import StoreDep, validate_tracking_id
from mock_apis.models import ApiError, ErrorResponse, EventsResponse, Page

router = APIRouter(prefix="/v1/shipments", tags=["shipments"])
ERRORS: dict[int | str, dict[str, object]] = {
    404: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}


def to_view(s: Shipment) -> ShipmentView:
    return ShipmentView(**s.model_dump(exclude={"events"}), latest_event=s.latest_event)


def _get(store: StoreDep, tracking_id: str) -> Shipment:
    validate_tracking_id(tracking_id)
    shipment = store.shipments.get(tracking_id)
    if shipment is None:
        raise ApiError(404, "SHIPMENT_NOT_FOUND", f"Shipment {tracking_id} was not found.")
    return shipment


@router.get("", response_model=Page[ShipmentView], responses=ERRORS)
def search_shipments(
    store: StoreDep,
    status: ShipmentStatus | None = None,
    carrier_id: str | None = None,
    destination: str | None = None,
    priority: Priority | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ShipmentView]:
    """Search/filter shipments with pagination (max 50 per page)."""
    rows = sorted(store.shipments.values(), key=lambda s: s.tracking_id)
    if status:
        rows = [s for s in rows if s.status == status]
    if carrier_id:
        rows = [s for s in rows if s.carrier_id == carrier_id]
    if destination:
        rows = [s for s in rows if s.destination.casefold() == destination.casefold()]
    if priority:
        rows = [s for s in rows if s.priority == priority]
    page = rows[offset : offset + limit]
    return Page[ShipmentView](items=[to_view(s) for s in page], total=len(rows), limit=limit, offset=offset)


@router.get("/{tracking_id}", response_model=ShipmentView, responses=ERRORS)
def get_shipment(tracking_id: str, store: StoreDep) -> ShipmentView:
    """Single shipment with its latest event only (not the full history)."""
    return to_view(_get(store, tracking_id))


@router.get("/{tracking_id}/events", response_model=EventsResponse, responses=ERRORS)
def get_events(tracking_id: str, store: StoreDep) -> EventsResponse:
    """Full tracking history, oldest first."""
    shipment = _get(store, tracking_id)
    return EventsResponse(tracking_id=tracking_id, events=sorted(shipment.events, key=lambda e: e.timestamp))
