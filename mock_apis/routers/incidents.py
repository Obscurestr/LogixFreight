from __future__ import annotations

from fastapi import APIRouter

from agent.domain import Incident, IncidentCreate
from mock_apis.deps import StoreDep
from mock_apis.models import ApiError, ErrorResponse

router = APIRouter(prefix="/v1/incidents", tags=["incidents"])


@router.post(
    "",
    response_model=Incident,
    status_code=201,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def create_incident(body: IncidentCreate, store: StoreDep) -> Incident:
    """Create an escalation incident for a shipment. Stored in memory."""
    if body.tracking_id not in store.shipments:
        raise ApiError(404, "SHIPMENT_NOT_FOUND", f"Shipment {body.tracking_id} was not found.")
    return store.create_incident(body)


@router.get("", response_model=list[Incident])
def list_incidents(store: StoreDep) -> list[Incident]:
    return store.incidents
