"""Shared FastAPI dependencies for the mock API routers."""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import Depends, Request

from agent.domain import ORDER_ID_PATTERN, TRACKING_ID_PATTERN
from mock_apis.models import ApiError
from mock_apis.store import Store


def get_store(request: Request) -> Store:
    store: Store = request.app.state.store
    return store


StoreDep = Annotated[Store, Depends(get_store)]


def validate_tracking_id(tracking_id: str) -> str:
    if not re.match(TRACKING_ID_PATTERN, tracking_id):
        raise ApiError(422, "INVALID_TRACKING_ID", "Tracking ID must be 'LG' followed by 8 digits.")
    return tracking_id


def validate_order_id(order_id: str) -> str:
    if not re.match(ORDER_ID_PATTERN, order_id):
        raise ApiError(422, "INVALID_ORDER_ID", "Order ID must be 'ORD-' followed by 6 digits.")
    return order_id
