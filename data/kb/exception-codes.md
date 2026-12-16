---
title: Tracking Exception Codes
doc_id: exception-codes
category: reference
last_updated: 2026-11-05
version: 1.5
---

# Tracking Exception Codes

Meaning of each `exception_code` that can appear on a tracking event, and the recommended action. Any exception makes the delay severity at least HIGH.

## CUSTOMS_HOLD

The shipment is held by customs. **Action:** contact the customs broker to identify the reason, request missing documents from the shipper, inform the customer. See the Customs Guide.

## ADDRESS_ISSUE

The delivery address is incomplete or wrong, or the recipient could not be found at the address. **Action:** contact the customer to confirm the address within 1 business day; the carrier holds the parcel at the local depot for up to 5 business days before returning it.

## DAMAGED

The parcel was damaged during handling. **Action:** the claim is opened automatically (see the Claims Process); request photos from the carrier, inform the customer and evaluate re-shipment.

## WEATHER

Transport is halted because of severe weather. **Action:** confirm the revised schedule with the carrier once roads reopen and notify the customer. Delays caused by officially declared severe weather are force majeure and excluded from the SLA.

## RECIPIENT_UNAVAILABLE

The recipient was not available at delivery. **Action:** the carrier makes a second attempt the next business day; arrange a delivery slot with the recipient. After two failed attempts the parcel goes to the nearest pickup point for 7 days.

## LOST

No scan within the lost-shipment threshold and an unsuccessful trace. **Action:** escalate to L3 for high-value shipments and start a lost-shipment claim.
