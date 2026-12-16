from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from agent.delay import config as cfg
from agent.delay.engine import assess, city_of, remaining_route, severity_for
from agent.domain import Carrier, Disruption, Order, Shipment, TrackingEvent, Warehouse
from mock_apis.store import Store

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def h(hours: float) -> datetime:
    return NOW + timedelta(hours=hours)


def event(
    at: float = -1, status: str = "AT_HUB", location: str = "Belgrade HUB", code: str | None = None
) -> TrackingEvent:
    return TrackingEvent(
        timestamp=h(at), location=location, status=status, description="scan", exception_code=code
    )  # type: ignore[arg-type]


def shipment(**kw: Any) -> Shipment:
    base: dict[str, Any] = {
        "tracking_id": "LG10000001",
        "order_id": "ORD-000001",
        "carrier_id": "swiftpost",
        "service_level": "EXPRESS",
        "origin": "Novi Sad",
        "destination": "Nis",
        "route": ["Novi Sad", "Belgrade", "Nis"],
        "created_at": h(-30),
        "promised_delivery": h(24),
        "current_eta": h(20),
        "status": "AT_HUB",
        "priority": "NORMAL",
        "events": [event()],
    }
    base.update(kw)
    return Shipment.model_validate(base)


def carrier(status: str = "OPERATIONAL") -> Carrier:
    return Carrier(carrier_id="swiftpost", name="SwiftPost", on_time_rate_30d=0.9, status=status)  # type: ignore[arg-type]


def disruption(
    locations: list[str] | None = None,
    carriers: list[str] | None = None,
    starts: float = -5,
    ends: float | None = 5,
) -> Disruption:
    return Disruption(
        disruption_id="DIS-1",
        type="WEATHER",
        affected_locations=locations or [],
        affected_carriers=carriers or [],
        severity="MEDIUM",
        starts_at=h(starts),
        ends_at=None if ends is None else h(ends),
        description="Snow",
    )


def warehouse(location: str = "Nis", util: float = 0.5) -> Warehouse:
    return Warehouse(warehouse_id="WH-X", location=location, capacity_utilization=util, backlog_parcels=10)


def order(tier: str = "STANDARD") -> Order:
    return Order(
        order_id="ORD-000001",
        customer_name="ACME",
        customer_tier=tier,  # type: ignore[arg-type]
        items=[],
        total_value_eur=1.0,
        tracking_ids=["LG10000001"],
    )


def run(s: Shipment, **kw: Any) -> Any:
    return assess(
        s,
        kw.get("events", s.events),
        kw.get("carrier", carrier()),
        kw.get("disruptions", []),
        kw.get("warehouses", []),
        kw.get("order"),
        kw.get("now", NOW),
    )


def codes(result: Any) -> set[str]:
    return {r.code for r in result.reasons}


# --- helpers -------------------------------------------------------------------------------------


def test_city_of() -> None:
    assert city_of("Belgrade HUB") == "belgrade"
    assert city_of(" Nis ") == "nis"
    assert city_of("novi sad hub") == "novi sad"


def test_remaining_route() -> None:
    route = ["Novi Sad", "Belgrade", "Nis"]
    assert remaining_route(route, None) == route
    assert remaining_route(route, event(location="Belgrade HUB")) == ["Belgrade", "Nis"]
    assert remaining_route(route, event(location="Somewhere")) == route


# --- no reasons ----------------------------------------------------------------------------------


def test_on_time_has_no_reasons() -> None:
    r = run(shipment())
    assert (r.is_delayed, r.at_risk, r.severity, r.delay_hours, r.reasons) == (False, False, "NONE", 0.0, [])
    assert r.recommended_action == cfg.RECOMMENDED_ACTIONS["NONE"]


# --- ETA_PAST_SLA / SLA_BREACHED ---------------------------------------------------------------


def test_eta_past_sla_boundary() -> None:
    assert "ETA_PAST_SLA" not in codes(run(shipment(current_eta=h(24))))
    r = run(shipment(current_eta=h(30)))
    assert codes(r) == {"ETA_PAST_SLA"}
    assert r.is_delayed and not r.at_risk and r.severity == "MEDIUM" and r.delay_hours == 6.0


def test_sla_breached_boundary() -> None:
    assert "SLA_BREACHED" not in codes(run(shipment(promised_delivery=NOW, current_eta=NOW)))
    r = run(shipment(promised_delivery=h(-2), current_eta=h(-2)))
    assert codes(r) == {"SLA_BREACHED"}
    assert r.delay_hours == 2.0


def test_delay_hours_is_max_of_eta_and_overdue() -> None:
    r = run(shipment(promised_delivery=h(-30), current_eta=h(6)))
    assert codes(r) == {"ETA_PAST_SLA", "SLA_BREACHED"}
    assert r.delay_hours == 36.0
    r = run(shipment(promised_delivery=h(-30), current_eta=h(-31)))
    assert r.delay_hours == 30.0


# --- STALE_TRACKING ------------------------------------------------------------------------------


@pytest.mark.parametrize(("level", "limit"), list(cfg.STALE_TRACKING_HOURS.items()))
def test_stale_tracking_boundaries(level: str, limit: float) -> None:
    at_limit = shipment(service_level=level, events=[event(at=-limit)])
    assert "STALE_TRACKING" not in codes(run(at_limit))
    over = shipment(service_level=level, events=[event(at=-limit - 0.01)])
    r = run(over)
    assert codes(r) == {"STALE_TRACKING"}
    assert r.at_risk and not r.is_delayed and r.severity == "LOW"
    assert r.recommended_action == cfg.RECOMMENDED_ACTIONS["LOW"]


def test_stale_without_events_uses_created_at() -> None:
    s = shipment(events=[], created_at=h(-13), status="CREATED")
    r = run(s)
    assert codes(r) == {"STALE_TRACKING"}
    assert r.reasons[0].evidence["last_location"] is None


# --- EXCEPTION_EVENT -----------------------------------------------------------------------------


def test_exception_event_is_high_even_without_delay() -> None:
    s = shipment(status="EXCEPTION", events=[event(status="EXCEPTION", code="CUSTOMS_HOLD")])
    r = run(s)
    assert codes(r) == {"EXCEPTION_EVENT"}
    assert r.is_delayed and r.severity == "HIGH" and r.delay_hours == 0.0
    assert r.recommended_action.endswith(cfg.EXCEPTION_ACTIONS["CUSTOMS_HOLD"])


def test_exception_unknown_code_uses_plain_action() -> None:
    s = shipment(status="EXCEPTION", events=[event(status="EXCEPTION", code="ALIENS")])
    assert run(s).recommended_action == cfg.RECOMMENDED_ACTIONS["HIGH"]


def test_exception_only_checked_on_latest_event() -> None:
    s = shipment(events=[event(at=-5, code="WEATHER"), event(at=-1)])
    assert "EXCEPTION_EVENT" not in codes(run(s))


def test_exception_with_long_delay_is_critical() -> None:
    s = shipment(
        status="EXCEPTION",
        promised_delivery=h(-80),
        current_eta=h(1),
        events=[event(status="EXCEPTION", code="DAMAGED")],
    )
    assert run(s).severity == "CRITICAL"


# --- DISRUPTION_ON_ROUTE -------------------------------------------------------------------------


def test_disruption_on_remaining_route() -> None:
    r = run(shipment(), disruptions=[disruption(locations=["nis"])])
    assert codes(r) == {"DISRUPTION_ON_ROUTE"}
    assert r.at_risk and r.severity == "LOW"
    assert r.reasons[0].evidence["disruption_id"] == "DIS-1"


def test_disruption_on_already_visited_location_is_ignored() -> None:
    assert run(shipment(), disruptions=[disruption(locations=["Novi Sad"])]).reasons == []


def test_disruption_affecting_carrier() -> None:
    r = run(shipment(), disruptions=[disruption(carriers=["swiftpost"])])
    assert codes(r) == {"DISRUPTION_ON_ROUTE"}
    assert "carrier swiftpost" in r.reasons[0].explanation


def test_disruption_for_other_carrier_or_place_is_ignored() -> None:
    assert run(shipment(), disruptions=[disruption(locations=["Sofia"], carriers=["eurolink"])]).reasons == []


@pytest.mark.parametrize(("starts", "ends"), [(-10, -1), (1, 10), (-10, 0)])
def test_inactive_disruptions_are_ignored(starts: float, ends: float) -> None:
    assert (
        run(shipment(), disruptions=[disruption(locations=["Nis"], starts=starts, ends=ends)]).reasons == []
    )


def test_open_ended_disruption_is_active() -> None:
    r = run(shipment(), disruptions=[disruption(locations=["Nis"], starts=0, ends=None)])
    assert codes(r) == {"DISRUPTION_ON_ROUTE"}


# --- CARRIER_DEGRADED ----------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["DEGRADED", "OUTAGE"])
def test_carrier_degraded(status: str) -> None:
    r = run(shipment(), carrier=carrier(status))
    assert codes(r) == {"CARRIER_DEGRADED"} and r.at_risk and r.severity == "LOW"


def test_missing_carrier_is_tolerated() -> None:
    assert run(shipment(), carrier=None).reasons == []


# --- HUB_CONGESTION ------------------------------------------------------------------------------


def test_hub_congestion_boundary() -> None:
    assert run(shipment(), warehouses=[warehouse("Nis", 0.9)]).reasons == []
    r = run(shipment(), warehouses=[warehouse("Nis", 0.91)])
    assert codes(r) == {"HUB_CONGESTION"} and r.at_risk


def test_hub_congestion_off_route_is_ignored() -> None:
    assert (
        run(shipment(), warehouses=[warehouse("Budapest", 0.99), warehouse("Novi Sad", 0.99)]).reasons == []
    )


# --- severity --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hours", "expected"),
    [(0.1, "MEDIUM"), (23.9, "MEDIUM"), (24.0, "HIGH"), (72.0, "HIGH"), (72.1, "CRITICAL")],
)
def test_severity_bands(hours: float, expected: str) -> None:
    r = run(shipment(promised_delivery=h(10), current_eta=h(10 + hours)))
    assert r.delay_hours == hours
    assert r.severity == expected


def test_high_upgraded_by_critical_priority() -> None:
    s = shipment(priority="CRITICAL", promised_delivery=h(10), current_eta=h(40))
    assert run(s).severity == "CRITICAL"


def test_high_upgraded_by_platinum_customer() -> None:
    s = shipment(promised_delivery=h(10), current_eta=h(40))
    assert run(s, order=order("PLATINUM")).severity == "CRITICAL"
    assert run(s, order=order("GOLD")).severity == "HIGH"


def test_medium_not_upgraded_by_platinum_or_priority() -> None:
    s = shipment(priority="CRITICAL", promised_delivery=h(10), current_eta=h(15))
    assert run(s, order=order("PLATINUM")).severity == "MEDIUM"


def test_severity_for_direct() -> None:
    assert severity_for(5, False, "NORMAL", None) == "MEDIUM"
    assert severity_for(5, True, "NORMAL", None) == "HIGH"
    assert severity_for(5, True, "HIGH", "PLATINUM") == "CRITICAL"


def test_delay_and_risk_combined_is_not_at_risk() -> None:
    r = run(shipment(current_eta=h(30)), carrier=carrier("DEGRADED"))
    assert codes(r) == {"ETA_PAST_SLA", "CARRIER_DEGRADED"}
    assert r.is_delayed and not r.at_risk and r.severity == "MEDIUM"
    assert r.recommended_action == cfg.RECOMMENDED_ACTIONS["MEDIUM"]


# --- closed shipments ------------------------------------------------------------------------------


def test_delivered_on_time() -> None:
    s = shipment(
        status="DELIVERED", events=[event(at=-5, status="DELIVERED", location="Nis")], promised_delivery=h(-1)
    )
    r = run(s)
    assert r.reasons == [] and r.severity == "NONE" and r.delay_hours == 0.0
    assert r.recommended_action == cfg.RECOMMENDED_ACTIONS["NONE"]


def test_delivered_late_is_informational() -> None:
    s = shipment(
        status="DELIVERED",
        events=[event(at=-5, status="DELIVERED", location="Nis")],
        promised_delivery=h(-13),
    )
    r = run(s, carrier=carrier("OUTAGE"), warehouses=[warehouse("Nis", 0.99)])
    assert codes(r) == {"DELIVERED_LATE"}
    assert not r.is_delayed and not r.at_risk and r.severity == "NONE" and r.delay_hours == 8.0
    assert r.recommended_action == cfg.DELIVERED_LATE_ACTION


def test_delivered_without_events_uses_eta() -> None:
    s = shipment(status="DELIVERED", events=[], promised_delivery=h(-10), current_eta=h(-8))
    r = run(s)
    assert codes(r) == {"DELIVERED_LATE"} and r.delay_hours == 2.0


@pytest.mark.parametrize("status", ["CANCELLED", "RETURNED"])
def test_closed_statuses(status: str) -> None:
    s = shipment(status=status, promised_delivery=h(-50), current_eta=h(-50), events=[event(at=-100)])
    r = run(s, carrier=carrier("OUTAGE"))
    assert r.reasons == [] and r.severity == "NONE" and not r.is_delayed and not r.at_risk
    assert r.recommended_action == cfg.CLOSED_ACTION


# --- seed distribution -----------------------------------------------------------------------------


def category(s: Shipment, result: Any) -> str:
    c = codes(result)
    if s.status == "DELIVERED":
        return "delivered"
    if s.status in ("CANCELLED", "RETURNED"):
        return "closed"
    if s.status == "EXCEPTION":
        return "exception"
    if result.is_delayed:
        return "late"
    if "STALE_TRACKING" in c:
        return "stuck"
    if result.at_risk:
        return "at_risk"
    return "on_time"


def test_seed_distribution_matches_spec(store: Store) -> None:
    disruptions = list(store.disruptions.values())
    warehouses = list(store.warehouses.values())
    order_by_tid = {tid: o for o in store.orders.values() for tid in o.tracking_ids}
    results = {}
    for s in store.shipments.values():
        r = assess(
            s,
            s.events,
            store.carriers[s.carrier_id],
            disruptions,
            warehouses,
            order_by_tid[s.tracking_id],
            store.now,
        )
        results[s.tracking_id] = (s, r)
    counts = Counter(category(s, r) for s, r in results.values())
    assert counts == {
        "on_time": 25,
        "delivered": 10,
        "late": 8,
        "stuck": 5,
        "exception": 5,
        "at_risk": 4,
        "closed": 3,
    }
    # exception statuses carry distinct codes
    exc_codes = {
        reason.evidence["exception_code"]
        for s, r in results.values()
        if s.status == "EXCEPTION"
        for reason in r.reasons
        if reason.code == "EXCEPTION_EVENT"
    }
    assert len(exc_codes) == 5
    # scenario fixtures
    assert results["LG10000042"][1].severity == "NONE"
    assert results["LG10000017"][1].is_delayed
    late_platinum = results["LG10000023"][1]
    assert late_platinum.severity == "CRITICAL" and late_platinum.delay_hours > 72
    assert sum(1 for s, r in results.values() if r.is_delayed and s.destination == "Nis") >= 3
    hub_risk = [r for _, r in results.values() if "HUB_CONGESTION" in codes(r) and r.at_risk]
    assert hub_risk
