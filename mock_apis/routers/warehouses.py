from __future__ import annotations

from fastapi import APIRouter

from agent.domain import Warehouse
from mock_apis.deps import StoreDep
from mock_apis.models import ApiError, ErrorResponse

router = APIRouter(prefix="/v1/warehouses", tags=["warehouses"])


@router.get("", response_model=list[Warehouse])
def list_warehouses(store: StoreDep) -> list[Warehouse]:
    return list(store.warehouses.values())


@router.get("/{warehouse_id}", response_model=Warehouse, responses={404: {"model": ErrorResponse}})
def get_warehouse(warehouse_id: str, store: StoreDep) -> Warehouse:
    warehouse = store.warehouses.get(warehouse_id)
    if warehouse is None:
        raise ApiError(404, "WAREHOUSE_NOT_FOUND", f"Warehouse {warehouse_id} was not found.")
    return warehouse
