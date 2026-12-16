from __future__ import annotations

from fastapi import APIRouter

from agent.domain import Carrier
from mock_apis.deps import StoreDep
from mock_apis.models import ApiError, ErrorResponse

router = APIRouter(prefix="/v1/carriers", tags=["carriers"])


@router.get("", response_model=list[Carrier])
def list_carriers(store: StoreDep) -> list[Carrier]:
    return list(store.carriers.values())


@router.get("/{carrier_id}", response_model=Carrier, responses={404: {"model": ErrorResponse}})
def get_carrier(carrier_id: str, store: StoreDep) -> Carrier:
    carrier = store.carriers.get(carrier_id)
    if carrier is None:
        raise ApiError(404, "CARRIER_NOT_FOUND", f"Carrier {carrier_id} was not found.")
    return carrier
