"""In-memory data store loaded from seed JSON. Offsets (`*_offset_h`) become absolute UTC timestamps."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agent.domain import Carrier, Disruption, Incident, IncidentCreate, Order, Shipment, Warehouse

OFFSET_SUFFIX = "_offset_h"


def _resolve(obj: Any, now: datetime) -> Any:
    """Recursively convert `<name>_offset_h` keys into `<name>` datetimes; drop `_private` keys."""
    if isinstance(obj, list):
        return [_resolve(x, now) for x in obj]
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            if key.startswith("_"):
                continue
            if key.endswith(OFFSET_SUFFIX):
                name = key[: -len(OFFSET_SUFFIX)]
                out[name] = None if value is None else now + timedelta(hours=float(value))
            else:
                out[key] = _resolve(value, now)
        return out
    return obj


class Store:
    def __init__(self, seed_dir: Path, now: datetime | None = None) -> None:
        self.now = now or datetime.now(UTC).replace(microsecond=0)
        self.seed_dir = seed_dir

        def load(name: str) -> list[dict[str, Any]]:
            path = seed_dir / f"{name}.json"
            if not path.exists():
                raise FileNotFoundError(f"Seed file {path} missing - run `make seed` first.")
            rows: list[dict[str, Any]] = _resolve(json.loads(path.read_text(encoding="utf-8")), self.now)
            return rows

        self.shipments: dict[str, Shipment] = {
            s.tracking_id: s for s in (Shipment.model_validate(r) for r in load("shipments"))
        }
        self.carriers: dict[str, Carrier] = {
            c.carrier_id: c for c in (Carrier.model_validate(r) for r in load("carriers"))
        }
        self.warehouses: dict[str, Warehouse] = {
            w.warehouse_id: w for w in (Warehouse.model_validate(r) for r in load("warehouses"))
        }
        self.disruptions: dict[str, Disruption] = {
            d.disruption_id: d for d in (Disruption.model_validate(r) for r in load("disruptions"))
        }
        self.orders: dict[str, Order] = {
            o.order_id: o for o in (Order.model_validate(r) for r in load("orders"))
        }
        self.incidents: list[Incident] = []

    def create_incident(self, data: IncidentCreate) -> Incident:
        incident = Incident(
            **data.model_dump(),
            incident_id=f"INC-{len(self.incidents) + 1:05d}",
            created_at=datetime.now(UTC).replace(microsecond=0),
        )
        self.incidents.append(incident)
        return incident
