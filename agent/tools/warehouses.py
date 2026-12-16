"""Hub / warehouse utilization tool."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agent.delay.config import HUB_CONGESTION_UTILIZATION
from agent.domain import Warehouse
from agent.tools.common import api_error
from agent.tools.registry import Tool, ToolContext


class WarehouseInput(BaseModel):
    warehouse_id: str | None = Field(default=None, description="Hub ID, e.g. 'WH-BUD'. Omit for all hubs.")


def _out(w: Warehouse) -> dict[str, Any]:
    return {
        "warehouse_id": w.warehouse_id,
        "location": w.location,
        "capacity_utilization": w.capacity_utilization,
        "backlog_parcels": w.backlog_parcels,
        "congested": w.capacity_utilization > HUB_CONGESTION_UTILIZATION,
    }


async def get_warehouse_status(args: WarehouseInput, ctx: ToolContext) -> dict[str, Any]:
    if args.warehouse_id:
        wid = args.warehouse_id.strip().upper()
        result = await ctx.api.get(f"/v1/warehouses/{wid}")
        if not result.ok:
            return api_error(result, warehouse_id=wid)
        rows = [Warehouse.model_validate(result.data)]
    else:
        result = await ctx.api.get("/v1/warehouses")
        if not result.ok:
            return api_error(result)
        rows = [Warehouse.model_validate(w) for w in result.data]
    return {"congestion_threshold": HUB_CONGESTION_UTILIZATION, "hubs": [_out(w) for w in rows]}


TOOLS = [
    Tool(
        name="get_warehouse_status",
        description=(
            "Get hub/warehouse capacity utilization and backlog. A hub is congested above 90% utilization. "
            "Use for 'Which hubs are congested right now?'."
        ),
        input_model=WarehouseInput,
        handler=get_warehouse_status,
    )
]
