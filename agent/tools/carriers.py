"""Carrier status tool."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agent.domain import Carrier
from agent.tools.common import api_error
from agent.tools.registry import Tool, ToolContext


class CarrierInput(BaseModel):
    carrier_id: str | None = Field(
        default=None, description="Carrier ID, e.g. 'balkanline'. Omit to get all carriers."
    )


def _carrier_out(c: Carrier) -> dict[str, Any]:
    out: dict[str, Any] = {
        "carrier_id": c.carrier_id,
        "name": c.name,
        "status": c.status,
        "on_time_rate_30d": c.on_time_rate_30d,
    }
    if c.notes:
        out["notes"] = c.notes
    return out


async def get_carrier_status(args: CarrierInput, ctx: ToolContext) -> dict[str, Any]:
    if args.carrier_id:
        cid = args.carrier_id.strip().lower()
        result = await ctx.api.get(f"/v1/carriers/{cid}")
        if not result.ok:
            return api_error(result, carrier_id=cid)
        return {"carriers": [_carrier_out(Carrier.model_validate(result.data))]}
    result = await ctx.api.get("/v1/carriers")
    if not result.ok:
        return api_error(result)
    return {"carriers": [_carrier_out(Carrier.model_validate(c)) for c in result.data]}


TOOLS = [
    Tool(
        name="get_carrier_status",
        description=(
            "Get the operational status (OPERATIONAL / DEGRADED / OUTAGE) and 30-day on-time rate of one "
            "carrier, or of all carriers when carrier_id is omitted. Use for 'Are there any carrier issues "
            "today?' (together with get_active_disruptions)."
        ),
        input_model=CarrierInput,
        handler=get_carrier_status,
    )
]
