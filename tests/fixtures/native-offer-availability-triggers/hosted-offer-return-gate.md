# Hosted offer return page: staging gate

The staging offer bridge currently sends Stripe success and cancellation to the generic
`/register/checkout/` page with `payment=return&checkout=…` or `payment=cancel`.
The current generic page does not resolve those parameters to an offer receipt. It must
not be treated as the verified offer confirmation page.

Stage a separate offer return route under the approved test origin. Validate browser
continuity with an opaque receipt token, do not return student data, and look up the
committed receipt only. The redirected browser and a Stripe checkout ID do not prove
payment or enrollment. Never create a registration, report payment, release a hold,
or call Stripe from a read-only return page.

Acceptance:
- Success before the signed payment notice: show verification pending.
- Signed notice and seating committed: show confirmed, based on the stored receipt.
- Paid but seating failed or needs review: say not confirmed and no second payment.
- Cancel or browser back: show no confirmed seat; do not release from the return page.
- Expired unpaid hold: allow return to the schedule, which supplies current availability.
- Missing/wrong receipt, conflicting query parameters, or server failure: nonrevealing
  unavailable/pending state; no retry that can duplicate the charge.
- Reloads are read-only. Existing seated bookings and recovery links remain unchanged.
