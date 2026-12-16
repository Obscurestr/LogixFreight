"""Canonical domain models (section 5 of the spec).

These models describe the contract of the logistics REST APIs. The mock API service
serves them and the agent parses API responses into them, so both sides share one
definition.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ShipmentStatus = Literal[
    "CREATED",
    "PICKED_UP",
    "IN_TRANSIT",
    "AT_HUB",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "EXCEPTION",
    "RETURNED",
    "CANCELLED",
]
ServiceLevel = Literal["EXPRESS", "STANDARD", "ECONOMY"]
Priority = Literal["NORMAL", "HIGH", "CRITICAL"]
CarrierStatus = Literal["OPERATIONAL", "DEGRADED", "OUTAGE"]
DisruptionType = Literal["WEATHER", "STRIKE", "BORDER", "HUB_CAPACITY", "SYSTEM"]
DisruptionSeverity = Literal["LOW", "MEDIUM", "HIGH"]
CustomerTier = Literal["STANDARD", "GOLD", "PLATINUM"]
IncidentSeverity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]

TRACKING_ID_PATTERN = r"^LG\d{8}$"
ORDER_ID_PATTERN = r"^ORD-\d{6}$"

TERMINAL_STATUSES: frozenset[str] = frozenset({"DELIVERED", "RETURNED", "CANCELLED"})


class TrackingEvent(BaseModel):
    timestamp: datetime
    location: str
    status: ShipmentStatus
    description: str
    exception_code: str | None = None


class ShipmentBase(BaseModel):
    tracking_id: str = Field(pattern=TRACKING_ID_PATTERN)
    order_id: str = Field(pattern=ORDER_ID_PATTERN)
    carrier_id: str
    service_level: ServiceLevel
    origin: str
    destination: str
    route: list[str]
    created_at: datetime
    promised_delivery: datetime
    current_eta: datetime
    status: ShipmentStatus
    priority: Priority


class Shipment(ShipmentBase):
    events: list[TrackingEvent]

    @property
    def latest_event(self) -> TrackingEvent | None:
        return max(self.events, key=lambda e: e.timestamp) if self.events else None


class ShipmentView(ShipmentBase):
    """Single-shipment API response: only the latest event, not the full history."""

    latest_event: TrackingEvent | None


class Carrier(BaseModel):
    carrier_id: str
    name: str
    on_time_rate_30d: float
    status: CarrierStatus
    notes: str | None = None


class Disruption(BaseModel):
    disruption_id: str
    type: DisruptionType
    affected_locations: list[str]
    affected_carriers: list[str]
    severity: DisruptionSeverity
    starts_at: datetime
    ends_at: datetime | None = None
    description: str

    def is_active(self, now: datetime) -> bool:
        return self.starts_at <= now and (self.ends_at is None or self.ends_at > now)


class Order(BaseModel):
    order_id: str = Field(pattern=ORDER_ID_PATTERN)
    customer_name: str
    customer_tier: CustomerTier
    items: list[dict[str, Any]]
    total_value_eur: float
    tracking_ids: list[str]


class Warehouse(BaseModel):
    warehouse_id: str
    location: str
    capacity_utilization: float
    backlog_parcels: int


class IncidentCreate(BaseModel):
    tracking_id: str = Field(pattern=TRACKING_ID_PATTERN)
    reason: str = Field(min_length=1, max_length=500)
    severity: IncidentSeverity
    summary: str = Field(min_length=1, max_length=2000)


class Incident(IncidentCreate):
    incident_id: str
    status: Literal["OPEN"] = "OPEN"
    created_at: datetime
