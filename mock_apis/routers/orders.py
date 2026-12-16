from __future__ import annotations

from fastapi import APIRouter

from agent.domain import Order
from mock_apis.deps import StoreDep, validate_order_id
from mock_apis.models import ApiError, ErrorResponse

router = APIRouter(prefix="/v1/orders", tags=["orders"])


@router.get(
    "/{order_id}",
    response_model=Order,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def get_order(order_id: str, store: StoreDep) -> Order:
    validate_order_id(order_id)
    order = store.orders.get(order_id)
    if order is None:
        raise ApiError(404, "ORDER_NOT_FOUND", f"Order {order_id} was not found.")
    return order
