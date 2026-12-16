"""Thresholds and action texts for the delay engine. No logic lives here."""

from __future__ import annotations

from typing import Final

# STALE_TRACKING: latest scan older than this many hours, per service level (strictly greater).
STALE_TRACKING_HOURS: Final[dict[str, float]] = {"EXPRESS": 12.0, "STANDARD": 36.0, "ECONOMY": 72.0}

# HUB_CONGESTION: hub utilization strictly above this share.
HUB_CONGESTION_UTILIZATION: Final[float] = 0.9

# Severity bands for an actual delay, in hours.
MEDIUM_MAX_HOURS: Final[float] = 24.0  # delay < 24h -> MEDIUM
HIGH_MAX_HOURS: Final[float] = 72.0  # 24h <= delay <= 72h -> HIGH; > 72h -> CRITICAL

# HIGH is upgraded to CRITICAL for these.
CRITICAL_PRIORITIES: Final[frozenset[str]] = frozenset({"CRITICAL"})
CRITICAL_CUSTOMER_TIERS: Final[frozenset[str]] = frozenset({"PLATINUM"})

# Carrier statuses that trigger CARRIER_DEGRADED.
DEGRADED_CARRIER_STATUSES: Final[frozenset[str]] = frozenset({"DEGRADED", "OUTAGE"})

RECOMMENDED_ACTIONS: Final[dict[str, str]] = {
    "NONE": "No action required.",
    "LOW": "Monitor the shipment and check with the carrier if there is no new scan soon.",
    "MEDIUM": "Contact the carrier for an updated ETA and notify the customer.",
    "HIGH": "Escalate to the carrier, notify the customer and open an incident.",
    "CRITICAL": (
        "Open a critical incident immediately, escalate to the Operations Duty Manager and contact "
        "the customer proactively about compensation."
    ),
}
CLOSED_ACTION: Final[str] = "No action required - the shipment is closed."
DELIVERED_LATE_ACTION: Final[str] = (
    "No operational action required; check whether the customer is eligible for compensation."
)

# Extra guidance appended for specific exception codes.
EXCEPTION_ACTIONS: Final[dict[str, str]] = {
    "CUSTOMS_HOLD": "Request the missing documents from the shipper and contact the customs broker.",
    "ADDRESS_ISSUE": "Confirm the delivery address with the customer.",
    "DAMAGED": "Start the damage claim process and inform the customer.",
    "WEATHER": "Confirm the revised schedule with the carrier once roads reopen.",
    "RECIPIENT_UNAVAILABLE": "Arrange a new delivery slot with the recipient.",
}
