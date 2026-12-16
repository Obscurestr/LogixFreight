---
title: Delivery SLA Policy
doc_id: sla-policy
category: policy
last_updated: 2026-10-01
version: 3.2
---

# Delivery SLA Policy

This policy defines the delivery windows Logix Freight promises to customers and what counts as a delay. The promised delivery date stored on every shipment (`promised_delivery`) is calculated from these windows at the moment the shipment is created.

## Service levels

Logix Freight sells three service levels:

- **EXPRESS** - fastest option, priority handling at every hub, departs on the first linehaul after pickup.
- **STANDARD** - default option for B2B and B2C parcels.
- **ECONOMY** - lowest price, consolidated linehauls, no weekend handling.

## Delivery windows by region

Windows are counted from pickup, in business days (Monday to Friday, excluding public holidays in the destination country). Cut-off time for same-day pickup is 15:00 local time.

### Domestic (Serbia)

Domestic covers all shipments with origin and destination in Serbia (e.g. Belgrade, Novi Sad, Nis, Kragujevac, Subotica).

| Service level | Delivery window |
|---|---|
| EXPRESS | Next business day, by 18:00 |
| STANDARD | 2 business days |
| ECONOMY | 4 business days |

### Regional (Western Balkans and neighbouring countries)

Regional covers shipments between Serbia and Croatia, Hungary, Bulgaria, Bosnia and Herzegovina, Montenegro and North Macedonia (e.g. Belgrade - Zagreb, Novi Sad - Budapest, Nis - Sofia).

| Service level | Delivery window |
|---|---|
| EXPRESS | 2 business days |
| STANDARD | 4 business days |
| ECONOMY | 7 business days |

Regional windows include standard customs clearance time for non-EU borders. Customs holds caused by missing or incorrect documents from the shipper are excluded from the SLA (see the Customs Guide).

### EU long-haul

EU long-haul covers shipments between Serbia and Austria or Germany (e.g. Belgrade - Vienna, Belgrade - Munich).

| Service level | Delivery window |
|---|---|
| EXPRESS | 3 business days |
| STANDARD | 5 business days |
| ECONOMY | 9 business days |

## What counts as a delay

A shipment is **delayed** when any of the following is true:

1. The carrier's current ETA is later than the promised delivery date (ETA past SLA).
2. The promised delivery date has passed and the shipment is not delivered (SLA breached).
3. The latest tracking event reports an exception (for example a customs hold or a damaged parcel).

A shipment is **at risk** when it is not yet late but there is a credible threat to the promised date: an active disruption on its remaining route, a degraded carrier, a congested hub on its route (above 90% utilization), or stale tracking.

### Stale tracking thresholds

Tracking is considered stale when there has been no scan for longer than:

- EXPRESS: 12 hours
- STANDARD: 36 hours
- ECONOMY: 72 hours

### Delay severity

| Severity | Definition |
|---|---|
| LOW | At risk only, no actual delay |
| MEDIUM | Delay below 24 hours |
| HIGH | Delay of 24 to 72 hours, or any exception event |
| CRITICAL | Delay above 72 hours, or a HIGH delay on a CRITICAL-priority shipment or for a PLATINUM customer |

## SLA exclusions

The SLA does not apply to delays caused by:

- force majeure (severe weather warnings issued by national authorities, natural disasters, border closures by governments);
- incorrect or incomplete address or documents provided by the shipper;
- the recipient being unavailable after two delivery attempts;
- shipments refused by the recipient.

Delays caused by carrier strikes or hub capacity problems are **not** excluded: they count against the SLA.
