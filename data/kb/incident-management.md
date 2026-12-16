---
title: Incident Management Procedure
doc_id: incident-management
category: procedure
last_updated: 2026-11-18
version: 2.0
---

# Incident Management Procedure

How operations opens, works and closes incidents for problem shipments. Incidents are the formal record that a delay or exception is being handled and by whom.

## When to open an incident

- Every HIGH or CRITICAL delay (see the Delay Handling SOP).
- Every exception event on a shipment, even if the delay is still small.
- A MEDIUM delay that the customer has complained about.
- Do **not** open incidents for LOW (at risk) shipments; monitor them instead.

Only one open incident is allowed per shipment. If an incident already exists, add notes to it instead of opening a new one.

## Required fields

| Field | Content |
|---|---|
| Tracking ID | The affected shipment (format `LG` + 8 digits). |
| Severity | Taken from the delay assessment: LOW, MEDIUM, HIGH or CRITICAL. Never lower the severity manually. |
| Reason | One line: the delay reason or exception code, e.g. "SLA breached; carrier DEGRADED". |
| Summary | What happened, what was done, and the next step. |

Incident IDs have the format `INC-` followed by 5 digits (e.g. INC-00042).

## Who may open incidents

Opening an incident is a write action available to **operators** only. Viewers can see shipment data and policies but cannot open incidents. Every incident is confirmed by the operator before it is created.

## Incident lifecycle

1. **OPEN** - created; the owner is the operator who opened it.
2. **IN_PROGRESS** - the carrier has been contacted or an escalation is running.
3. **RESOLVED** - the shipment is delivered, returned or re-shipped and the customer was informed.
4. **CLOSED** - the owner added the root-cause note (carrier, hub, customs, weather, address, other) and, if relevant, the compensation decision.

## Response targets

| Severity | Incident opened within | First update to the customer |
|---|---|---|
| HIGH | 2 hours of detection | 2 business hours |
| CRITICAL | Immediately | 1 hour (PLATINUM: account manager) |

## Multiple shipments with the same cause

When one cause (for example a carrier outage or a congested hub) affects more than 10 shipments, open one incident per shipment for HIGH and CRITICAL cases and inform L2, who opens a network-level disruption. L4 is informed if more than 10 shipments are CRITICAL at the same time.
