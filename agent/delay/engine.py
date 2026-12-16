"""Deterministic delay engine (spec section 8). Pure functions, no I/O, no LLM."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from agent.delay import config as cfg
from agent.domain import Carrier, Disruption, Order, ShipmentBase, TrackingEvent, Warehouse

Severity = Literal["NONE", "LOW", "MEDIUM", "HIGH", "CRITICAL"]
ReasonCode = Literal[
    "ETA_PAST_SLA",
    "SLA_BREACHED",
    "STALE_TRACKING",
    "EXCEPTION_EVENT",
    "DISRUPTION_ON_ROUTE",
    "CARRIER_DEGRADED",
    "HUB_CONGESTION",
    "DELIVERED_LATE",
]

DELAY_CODES: frozenset[str] = frozenset({"ETA_PAST_SLA", "SLA_BREACHED", "EXCEPTION_EVENT"})
RISK_CODES: frozenset[str] = frozenset(
    {"DISRUPTION_ON_ROUTE", "CARRIER_DEGRADED", "HUB_CONGESTION", "STALE_TRACKING"}
)


class DelayReason(BaseModel):
    code: ReasonCode
    explanation: str
    evidence: dict[str, Any] = Field(default_factory=dict)


class DelayAssessment(BaseModel):
    tracking_id: str
    is_delayed: bool
    at_risk: bool
    severity: Severity
    delay_hours: float
    reasons: list[DelayReason]
    recommended_action: str


def _hours(delta_seconds: float) -> float:
    return round(delta_seconds / 3600, 1)


def city_of(location: str) -> str:
    """'Belgrade HUB' -> 'belgrade'."""
    loc = location.strip()
    if loc.upper().endswith(" HUB"):
        loc = loc[:-4]
    return loc.strip().casefold()


def remaining_route(route: Sequence[str], latest: TrackingEvent | None) -> list[str]:
    """Route from the current location (inclusive) to the destination."""
    if latest is None:
        return list(route)
    current = city_of(latest.location)
    for i, stop in enumerate(route):
        if stop.casefold() == current:
            return list(route[i:])
    return list(route)


def _latest(events: Sequence[TrackingEvent]) -> TrackingEvent | None:
    return max(events, key=lambda e: e.timestamp) if events else None


def severity_for(
    delay_hours: float, has_exception: bool, priority: str, customer_tier: str | None
) -> Severity:
    """Severity of an actual delay."""
    severity: Severity
    if delay_hours > cfg.HIGH_MAX_HOURS:
        severity = "CRITICAL"
    elif delay_hours >= cfg.MEDIUM_MAX_HOURS or has_exception:
        severity = "HIGH"
    else:
        severity = "MEDIUM"
    if severity == "HIGH" and (
        priority in cfg.CRITICAL_PRIORITIES or (customer_tier or "") in cfg.CRITICAL_CUSTOMER_TIERS
    ):
        severity = "CRITICAL"
    return severity


def _closed(shipment: ShipmentBase, latest: TrackingEvent | None) -> DelayAssessment:
    if shipment.status != "DELIVERED":
        return DelayAssessment(
            tracking_id=shipment.tracking_id,
            is_delayed=False,
            at_risk=False,
            severity="NONE",
            delay_hours=0.0,
            reasons=[],
            recommended_action=cfg.CLOSED_ACTION,
        )
    delivered_at = latest.timestamp if latest else shipment.current_eta
    late_s = (delivered_at - shipment.promised_delivery).total_seconds()
    reasons: list[DelayReason] = []
    if late_s > 0:
        reasons.append(
            DelayReason(
                code="DELIVERED_LATE",
                explanation=f"Delivered {_hours(late_s)}h after the promised delivery time (informational).",
                evidence={"delivered_at": delivered_at, "promised_delivery": shipment.promised_delivery},
            )
        )
    return DelayAssessment(
        tracking_id=shipment.tracking_id,
        is_delayed=False,
        at_risk=False,
        severity="NONE",
        delay_hours=max(0.0, _hours(late_s)),
        reasons=reasons,
        recommended_action=cfg.DELIVERED_LATE_ACTION if reasons else cfg.RECOMMENDED_ACTIONS["NONE"],
    )


def assess(
    shipment: ShipmentBase,
    events: Sequence[TrackingEvent],
    carrier: Carrier | None,
    disruptions: Sequence[Disruption],
    warehouses: Sequence[Warehouse],
    order: Order | None,
    now: datetime,
) -> DelayAssessment:
    """Assess whether a shipment is late (or at risk) and why."""
    latest = _latest(events)
    if shipment.status in ("DELIVERED", "CANCELLED", "RETURNED"):
        return _closed(shipment, latest)

    reasons: list[DelayReason] = []
    promised = shipment.promised_delivery

    eta_late_s = (shipment.current_eta - promised).total_seconds()
    if eta_late_s > 0:
        reasons.append(
            DelayReason(
                code="ETA_PAST_SLA",
                explanation=f"Carrier ETA is {_hours(eta_late_s)}h after the promised delivery time.",
                evidence={"current_eta": shipment.current_eta, "promised_delivery": promised},
            )
        )

    overdue_s = (now - promised).total_seconds()
    if overdue_s > 0:
        reasons.append(
            DelayReason(
                code="SLA_BREACHED",
                explanation=f"The promised delivery time passed {_hours(overdue_s)}h ago.",
                evidence={"promised_delivery": promised},
            )
        )

    last_scan = latest.timestamp if latest else shipment.created_at
    scan_age_h = (now - last_scan).total_seconds() / 3600
    stale_limit = cfg.STALE_TRACKING_HOURS[shipment.service_level]
    if scan_age_h > stale_limit:
        reasons.append(
            DelayReason(
                code="STALE_TRACKING",
                explanation=(
                    f"No tracking scan for {round(scan_age_h, 1)}h; the limit for {shipment.service_level} "
                    f"is {stale_limit:g}h."
                ),
                evidence={"last_scan": last_scan, "last_location": latest.location if latest else None},
            )
        )

    exception_code = latest.exception_code if latest else None
    if latest is not None and exception_code:
        reasons.append(
            DelayReason(
                code="EXCEPTION_EVENT",
                explanation=f"Latest tracking event reports exception {exception_code}: {latest.description}",
                evidence={
                    "exception_code": exception_code,
                    "location": latest.location,
                    "at": latest.timestamp,
                },
            )
        )

    ahead = remaining_route(shipment.route, latest)
    ahead_cf = {c.casefold() for c in ahead}
    for d in disruptions:
        if not d.is_active(now):
            continue
        hit_locations = [loc for loc in d.affected_locations if loc.casefold() in ahead_cf]
        hit_carrier = shipment.carrier_id in d.affected_carriers
        if hit_locations or hit_carrier:
            target = ", ".join(hit_locations) if hit_locations else f"carrier {shipment.carrier_id}"
            reasons.append(
                DelayReason(
                    code="DISRUPTION_ON_ROUTE",
                    explanation=(
                        f"Active {d.type} disruption ({d.severity}) affecting {target}: {d.description}"
                    ),
                    evidence={
                        "disruption_id": d.disruption_id,
                        "locations": hit_locations,
                        "carrier": hit_carrier,
                    },
                )
            )

    if carrier is not None and carrier.status in cfg.DEGRADED_CARRIER_STATUSES:
        reasons.append(
            DelayReason(
                code="CARRIER_DEGRADED",
                explanation=f"Carrier {carrier.name} status is {carrier.status}.",
                evidence={"carrier_id": carrier.carrier_id, "status": carrier.status, "notes": carrier.notes},
            )
        )

    for w in warehouses:
        if w.location.casefold() in ahead_cf and w.capacity_utilization > cfg.HUB_CONGESTION_UTILIZATION:
            reasons.append(
                DelayReason(
                    code="HUB_CONGESTION",
                    explanation=(
                        f"Hub {w.warehouse_id} ({w.location}) on the remaining route is at "
                        f"{round(w.capacity_utilization * 100)}% capacity."
                    ),
                    evidence={
                        "warehouse_id": w.warehouse_id,
                        "capacity_utilization": w.capacity_utilization,
                        "backlog_parcels": w.backlog_parcels,
                    },
                )
            )

    codes = {r.code for r in reasons}
    is_delayed = bool(codes & DELAY_CODES)
    at_risk = not is_delayed and bool(codes & RISK_CODES)
    delay_hours = max(0.0, _hours(eta_late_s), _hours(overdue_s))

    severity: Severity
    if is_delayed:
        severity = severity_for(
            delay_hours, "EXCEPTION_EVENT" in codes, shipment.priority, order.customer_tier if order else None
        )
    elif at_risk:
        severity = "LOW"
    else:
        severity = "NONE"

    action = cfg.RECOMMENDED_ACTIONS[severity]
    if exception_code and exception_code in cfg.EXCEPTION_ACTIONS:
        action = f"{action} {cfg.EXCEPTION_ACTIONS[exception_code]}"

    return DelayAssessment(
        tracking_id=shipment.tracking_id,
        is_delayed=is_delayed,
        at_risk=at_risk,
        severity=severity,
        delay_hours=delay_hours,
        reasons=reasons,
        recommended_action=action,
    )
