"""Write actions. Guarded by the registry: operator role + explicit user confirmation."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agent.domain import Incident, IncidentSeverity
from agent.formatting import jsonable
from agent.tools.common import api_error, invalid_tracking_id, normalize_id
from agent.tools.registry import Tool, ToolContext


class CreateIncidentInput(BaseModel):
    tracking_id: str = Field(description="Tracking ID of the affected shipment (LG + 8 digits).")
    reason: str = Field(min_length=1, max_length=500, description="Short reason, e.g. 'SLA breached by 36h'.")
    severity: IncidentSeverity = Field(
        description="Incident severity, normally the delay severity from check_delay."
    )
    summary: str = Field(
        min_length=1, max_length=2000, description="One-paragraph summary for the on-call team."
    )


async def create_incident(args: CreateIncidentInput, ctx: ToolContext) -> dict[str, Any]:
    tid = normalize_id(args.tracking_id)
    if (err := invalid_tracking_id(tid)) is not None:
        return err
    payload = args.model_dump() | {"tracking_id": tid}
    result = await ctx.api.post("/v1/incidents", json=payload)
    if not result.ok:
        return api_error(result, tracking_id=tid)
    incident = Incident.model_validate(result.data)
    out: dict[str, Any] = jsonable(
        {
            "executed": True,
            "incident_id": incident.incident_id,
            "status": incident.status,
            "tracking_id": incident.tracking_id,
            "severity": incident.severity,
            "created_at": incident.created_at,
        },
        ctx.tz,
    )
    return out


TOOLS = [
    Tool(
        name="create_incident",
        description=(
            "WRITE ACTION: open an escalation incident for a shipment. The first call never executes: it "
            "returns CONFIRMATION_REQUIRED with the proposal, which you must show to the user (reason, "
            "severity, summary) and ask them to confirm. Call it again with the same tracking_id only after "
            "the user explicitly confirms in their next message."
        ),
        input_model=CreateIncidentInput,
        handler=create_incident,
        write=True,
    )
]
