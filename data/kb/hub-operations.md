---
title: Hub Operations
doc_id: hub-operations
category: operations
last_updated: 2026-10-28
version: 1.9
---

# Hub Operations

Working hours, capacity and congestion handling at the Logix Freight hub network.

## Hub network

| Hub ID | Location | Role | Working hours |
|---|---|---|---|
| WH-BEG | Belgrade | Main national hub, international gateway | 24/7 |
| WH-NSD | Novi Sad | Northern Serbia hub, gateway to Hungary | Mon-Sat 06:00-22:00 |
| WH-NIS | Nis | Southern Serbia hub, gateway to Bulgaria | Mon-Sat 06:00-22:00 |
| WH-BUD | Budapest | Partner hub for Hungary and Central Europe transit | 24/7 |

Partner terminals in Zagreb, Vienna, Munich and Sofia are operated by the carriers.

## Capacity and congestion

- Utilization is measured as parcels on site divided by nominal sorting capacity, refreshed every 30 minutes.
- **Above 80%:** the hub manager activates overtime shifts.
- **Above 90%:** the hub is considered **congested**. Shipments routed through it are flagged at risk, non-urgent ECONOMY linehauls are postponed, and EXPRESS parcels are sorted first.
- Above 90% for more than 12 hours: the hub manager escalates to L2 and Network Planning evaluates re-routing (for example Budapest traffic through Novi Sad).

## Sorting priorities

1. EXPRESS and CRITICAL-priority shipments
2. STANDARD shipments with a promised date within 24 hours
3. Remaining STANDARD shipments
4. ECONOMY shipments

## Linehaul cut-offs

Outbound linehauls from WH-BEG depart at 21:00 (domestic) and 23:00 (international). Parcels scanned in after the cut-off leave on the next departure.
