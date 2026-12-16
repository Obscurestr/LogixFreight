---
title: Shipment Status Glossary
doc_id: shipment-status-glossary
category: reference
last_updated: 2026-11-20
version: 1.2
---

# Shipment Status Glossary

Meaning of the status values shown on shipments, carriers and orders, and what operations staff should do with each.

## Shipment status

| Status | Meaning | Typical next status |
|---|---|---|
| CREATED | Label created by the shipper; the carrier has not collected the parcel yet. | PICKED_UP |
| PICKED_UP | The carrier collected the parcel from the shipper. | IN_TRANSIT or AT_HUB |
| IN_TRANSIT | The parcel is on a linehaul between two locations. No scans are expected while it travels. | AT_HUB |
| AT_HUB | The parcel was scanned in at a hub or partner terminal and waits for sorting or the next linehaul. | IN_TRANSIT or OUT_FOR_DELIVERY |
| OUT_FOR_DELIVERY | The parcel is on the final delivery vehicle. Address changes are no longer possible. | DELIVERED |
| DELIVERED | Proof of delivery recorded. Final status. | - |
| EXCEPTION | The latest event reports a problem (see Tracking Exception Codes). Any exception makes the delay severity at least HIGH. | Depends on the exception |
| RETURNED | The parcel was returned to the sender (refused, undeliverable or unpaid duties). Final status. | - |
| CANCELLED | The sender cancelled the shipment before pickup. Final status. | - |

A shipment that stays in CREATED for more than one business day after the booked pickup date is a missed pickup: contact the carrier and ask for a new pickup slot.

## Shipment priority

- **NORMAL** - default.
- **HIGH** - sorted ahead of other parcels of the same service level.
- **CRITICAL** - business-critical goods (for example production spare parts or medical supplies). A HIGH delay on a CRITICAL-priority shipment is treated as CRITICAL (see the SLA Policy).

## Carrier status

| Status | Meaning | Action |
|---|---|---|
| OPERATIONAL | Carrier works normally. | None |
| DEGRADED | Reduced capacity or slower handling (strike, staff shortage, IT problems). Shipments with this carrier are at risk. | Monitor; after 24 hours escalate to L2, who evaluates re-routing. |
| OUTAGE | Carrier cannot move parcels. | Escalate to L3 immediately (see the Escalation Matrix). |

## Customer tiers

Orders carry the customer tier, which drives compensation and escalation: **STANDARD**, **GOLD** and **PLATINUM**. PLATINUM customers have a dedicated account manager and receive compensation proactively (see the Customer Compensation Policy).
