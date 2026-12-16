---
title: Returns and Failed Delivery Procedure
doc_id: returns-failed-delivery
category: procedure
last_updated: 2026-11-12
version: 1.4
---

# Returns and Failed Delivery Procedure

What happens when a parcel cannot be delivered, when the recipient refuses it, and how returns to the sender are handled.

## Failed delivery attempts

1. **First attempt fails** (recipient not available): the carrier leaves a notice and records the RECIPIENT_UNAVAILABLE exception. A second attempt is made the next business day.
2. **Second attempt fails:** the parcel goes to the nearest pickup point and waits **7 calendar days**. The recipient is notified by SMS and email.
3. **Not collected within 7 days:** the parcel is returned to the sender (status RETURNED).

Operations should contact the recipient after the first failed attempt to agree a delivery slot or an alternative address.

## Address problems

- An ADDRESS_ISSUE exception is raised when the address is incomplete or wrong.
- Support must contact the customer to confirm the address within **1 business day**.
- The carrier holds the parcel at the local depot for up to **5 business days**; without a corrected address it is returned to the sender.
- Address corrections are free within the same city. A change to another city is charged as a new domestic shipment and may change the promised delivery date.

## Refused shipments

If the recipient refuses the parcel at the door, the driver records the reason and the parcel is returned to the sender on the next linehaul. Refused shipments are excluded from the SLA and from delay compensation.

## Return costs

| Reason for return | Who pays the return |
|---|---|
| Recipient unavailable or not collected | Sender |
| Wrong address provided by the shipper | Sender |
| Refused by the recipient | Sender |
| Unpaid import duty and VAT (DAP) | Sender, plus storage fees charged by customs |
| Damage or handling error by Logix Freight or the carrier | Logix Freight (no charge) |

Return transit follows the STANDARD delivery window for the route.

## Customer returns (B2C)

For e-commerce shippers with the returns service, the end customer can book a return with the original tracking ID within 14 days of delivery. The return gets a new tracking ID and is delivered to the shipper's returns address on the STANDARD window.
