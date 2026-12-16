"""Active disruptions tool."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agent.domain import Disruption
from agent.formatting import jsonable
from agent.tools.common import api_error
from agent.tools.registry import Tool, ToolContext


class DisruptionsInput(BaseModel):
    location: str | None = Field(
        default=None, description="Only disruptions affecting this city, e.g. 'Sofia'."
    )
    carrier_id: str | None = Field(default=None, description="Only disruptions affecting this carrier.")


async def fetch_active_disruptions(ctx: ToolContext, **filters: Any) -> list[Disruption] | dict[str, Any]:
    result = await ctx.api.get("/v1/disruptions", params={"active": "true", **filters})
    if not result.ok:
        return api_error(result)
    return [Disruption.model_validate(d) for d in result.data]


async def get_active_disruptions(args: DisruptionsInput, ctx: ToolContext) -> dict[str, Any]:
    rows = await fetch_active_disruptions(ctx, location=args.location, carrier_id=args.carrier_id)
    if isinstance(rows, dict):
        return rows
    return {
        "count": len(rows),
        "disruptions": [
            jsonable(
                {
                    "disruption_id": d.disruption_id,
                    "type": d.type,
                    "severity": d.severity,
                    "affected_locations": d.affected_locations or None,
                    "affected_carriers": d.affected_carriers or None,
                    "starts_at": d.starts_at,
                    "ends_at": d.ends_at,
                    "description": d.description,
                },
                ctx.tz,
            )
            for d in rows
        ],
    }


TOOLS = [
    Tool(
        name="get_active_disruptions",
        description=(
            "List currently active disruptions (weather, strikes, border queues, hub capacity, system "
            "outages), optionally filtered by city or carrier. Use for 'Is anything affecting deliveries to "
            "Sofia?' or 'Are there any carrier issues today?'."
        ),
        input_model=DisruptionsInput,
        handler=get_active_disruptions,
    )
]
