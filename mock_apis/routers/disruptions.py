from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter

from agent.domain import Disruption
from mock_apis.deps import StoreDep

router = APIRouter(prefix="/v1/disruptions", tags=["disruptions"])


@router.get("", response_model=list[Disruption])
def list_disruptions(
    store: StoreDep, active: bool | None = None, location: str | None = None, carrier_id: str | None = None
) -> list[Disruption]:
    now = datetime.now(UTC)
    rows = list(store.disruptions.values())
    if active is not None:
        rows = [d for d in rows if d.is_active(now) == active]
    if location:
        rows = [d for d in rows if location.casefold() in (x.casefold() for x in d.affected_locations)]
    if carrier_id:
        rows = [d for d in rows if carrier_id in d.affected_carriers]
    return rows
