"""Order tool: order details plus the status of every shipment in it."""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel, Field

from agent.domain import Order
from agent.tools.common import api_error, invalid_order_id, normalize_id, shipment_summary
from agent.tools.registry import Tool, ToolContext
from agent.tools.shipments import fetch_shipment


class OrderInput(BaseModel):
    order_id: str = Field(description="Order ID: 'ORD-' followed by 6 digits, e.g. ORD-000123.")


async def fetch_order(order_id: str, ctx: ToolContext) -> Order | dict[str, Any]:
    oid = normalize_id(order_id)
    if (err := invalid_order_id(oid)) is not None:
        return err
    result = await ctx.api.get(f"/v1/orders/{oid}")
    if not result.ok:
        return api_error(result, order_id=oid)
    return Order.model_validate(result.data)


async def get_order(args: OrderInput, ctx: ToolContext) -> dict[str, Any]:
    order = await fetch_order(args.order_id, ctx)
    if isinstance(order, dict):
        return order
    fetched = await asyncio.gather(*(fetch_shipment(t, ctx) for t in order.tracking_ids))
    shipments = [s if isinstance(s, dict) else shipment_summary(s, ctx) for s in fetched]
    return {
        "order_id": order.order_id,
        "customer_name": order.customer_name,
        "customer_tier": order.customer_tier,
        "total_value_eur": order.total_value_eur,
        "items": [{"name": i.get("name"), "quantity": i.get("quantity")} for i in order.items],
        "shipments": shipments,
    }


TOOLS = [
    Tool(
        name="get_order",
        description=(
            "Get an order (customer, tier, value, items) together with the current status of all of its "
            "shipments. Use for 'What is the status of order ORD-000123?'."
        ),
        input_model=OrderInput,
        handler=get_order,
    )
]
