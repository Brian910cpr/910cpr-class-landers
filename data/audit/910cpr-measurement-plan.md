# 910CPR measurement plan: consistent through site changes

Status: proposed; nothing in this plan enables production collection. The draft in this branch fixes only the exact-session email click observer. Verify GA4 property, stream, measurement ID and production host before changing collection.

Use one verified production web stream for 910CPR going forward. Keep the existing Enrollware reports for history; don't sum properties or retag legacy and preview sites to make reports look complete. A single deployed tag can report many distinct actions. Fire on the action, not on a CSS selector, button label, page title, or reload.

## Event contract

| Touch point | When to count | Source |
|---|---|---|
| Course page viewed | One view of a public course entry page; report by family and entry channel | Production analytics |
| Availability shown | First resolved calendar in a journey; distinguish eligible dates from true no-times, stale feed, or fetch failure | Calendar after validating the response |
| Session selected | Intentional selection of a real listed slot; distinguish a request-only slot from online checkout | Selector action |
| Request button clicked | Exact request action opens an email draft. This never means sent, received, or booked | Browser click |
| Class request received | Deduplicated matching message actually received in the 910CPR work inbox | Gmail intake |
| Group quote received | A submitted quote request is durably saved | LanderWare quote record |
| Checkout started | A valid order attempt is accepted; keep unpaid, expired and unavailable separate | Canonical checkout record |
| Seat confirmed | A real student is committed to the verified class; don't count invoice drafts or seat holds | LanderWare registration |
| Payment received | Verified paid order recorded once, net refunds tracked separately; company billing and paid retail are distinct | Stripe reconciled with LanderWare |

Make failures measurable without creating fake leads: no eligible times, feed unavailable, invalid/expired offer, checkout start failed, payment expired/declined where available, and paid order not yet seated. Payment and seating are independent. Follow up on paid-but-unseated promptly. Measure confirmed seats per student and paid conversion per order, not per student.

## Make comparisons meaningful

- Preserve event names and definitions as layouts move. Attach a short, stable flow label such as `email_request` or `native_checkout`, a low-cardinality journey version only when behavior changes, and a course family. Use release annotations for the actual switch dates; don't use a new tag or event name for each daily build.
- Segment by acquisition source, course family, and public production hostname. Keep staff opt-out and previews out of production collection. Do not count anonymous browsers as known customers. No names, email addresses, phone numbers, billing codes, mailto bodies, raw query strings, or schedule/seat identifiers sent to GA.
- Give each stage a verified source. A request button and a received email are different numbers. Unless privacy-safe first-party correlation is implemented and verified, show email-click and inbox counts separately; don't subtract them and call the difference abandonment. For native checkout, calculate abandonment only from matched eligible attempts after the hold and late-payment windows, with expiry, cancellations and unresolved payments labeled.
- Weekly business view: measured traffic by course/source; requests received; seats confirmed; paid orders/revenue; group leads; and top availability or payment blockers. Treat LanderWare and Stripe as business totals, with aggregate attribution only where source is known. Unknown stays unknown.

## Acceptance before activation

1. Verify the two properties' stream URLs, G-IDs and Hostname + Events exports for matching dates. Confirm the exact intended data destination. Don't change property filters or collect test traffic into production.
2. On an approved isolated test stream, run the same checkout-independent matrix for all eight public families: BLS, Heartsaver, ACLS, PALS, Red Cross, HSI, Family & Friends, and USCG. Verify on desktop and mobile that each family reports its own course choice, calendar state, and exact request click once. Include selected variants where present (for example BLS Initial, Renewal, and Skills), opt-out, nonproduction host, empty/expired calendar, and existing skills vs full-course routes. The isolated click observer fixture already covers all eight email-link formats; this does not yet prove browser delivery to GA4. Test the separate real paid Stripe Test order through LanderWare only on the checkout pilot.
3. Release the shared calendar/request instrumentation to all eight families once the full matrix and correct GA destination pass. Keep existing site behavior unchanged and report the first week by family. For paid analytics, align with the separate checkout pilot and only count proven paid/confirmed states. Do not enable checkout for any family merely to test tracking. Do not publish claim-level reporting or mix timelines until reconciliation passes.
