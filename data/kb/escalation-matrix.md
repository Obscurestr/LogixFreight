---
title: Escalation Matrix
doc_id: escalation-matrix
category: procedure
last_updated: 2026-09-30
version: 1.8
---

# Escalation Matrix

Who to escalate to, through which channel and within what timeframe. Timeframes start when the issue is detected.

## Escalation levels

| Level | Owner | Channel | Response time |
|---|---|---|---|
| L1 | Operations agent on shift | Operations queue | 4 business hours |
| L2 | Team lead, Operations | Operations Slack channel #ops-escalations | 2 hours |
| L3 | Operations Duty Manager | On-call phone +381 11 400 9000 | 30 minutes, 24/7 |
| L4 | Head of Operations | Email and phone | Same business day |

## When to escalate

### By delay severity

- **LOW** - no escalation, L1 monitors.
- **MEDIUM** - L1 handles; escalate to L2 if the carrier does not provide an updated ETA within 4 hours.
- **HIGH** - L2 must be informed within 2 hours; L2 contacts the carrier account manager.
- **CRITICAL** - L3 (Operations Duty Manager) within 30 minutes. L4 is informed if more than 10 shipments are CRITICAL at the same time or a PLATINUM customer has more than one CRITICAL shipment.

### Other triggers

- Carrier status OUTAGE: L3 immediately.
- Carrier status DEGRADED for more than 24 hours: L2, who evaluates re-routing to another carrier.
- Hub utilization above 90% for more than 12 hours: L2 informs the hub manager and Network Planning.
- Suspected theft or a lost high-value shipment (above 5,000 EUR): L3 and Security.

## Carrier account managers

Carrier escalation contacts are listed in each carrier's guide (Carrier guides). Always use the escalation contact, not the general customer line, for HIGH and CRITICAL cases.
