# Profile options after the base Heartsaver checkout proof

This is a staging acceptance contract, not a production adapter. Keep the
existing request links and the no-add-on Heartsaver pilot separate. Do not
change the pilot price or add a fake paid/sponsored path to pass a test.

## Reuse the installed native order contract

The existing public-registration generic path uses a normalized private
`native_checkout_profile`, resolves choices separately for each student,
and hands those selections to `reserve_native_checkout_order`. The reserve
procedure binds one profile snapshot, and labels each order student with a
`selected_options.clientIndex`. Native finalization uses the index to copy
only that student's profile input to their registration, and consumes each
row's `selected_addons` for fulfillment. There must be one order and one
canonical finalizer, not a second class or duplicate email/invoice writer.

The Calendar pilot currently persists only basic student contacts; its
projection emits empty add-ons and a minimal profile snapshot. Connecting
the browser controls to it as-is would lose student choices. Do not change
that behavior incidentally during the base Heartsaver test.

## Safe integration options

Prefer the existing native order/reserve procedure when the Calendar can
resolve a verified exact offer through its supported materialization contract,
and when it shares the same atomic capacity, conflict and price checks.
Do not call it with a synthetic class ID or pass a made-up profile version.

For other dynamic offers, extend the single private calendar claim transaction
to resolve and lock the applicable profile and catalog. Then store its revision,
per-student normalized server inputs, their authoritative price/add-ons and
the exact total alongside the hold. No checkout opens until that snapshot
commits. If an expected price or profile version differs, require a new
review; do not silently charge a changed amount. Strip private codes and
identities from public offer and receipt responses. Keep order/student
indexes stable across retry, and reject a changed payload on the same ID.

When the matching Stripe notification arrives, copy the committed snapshot
and authenticated provider evidence into the existing native order contract.
Do not recompute options from today's mutable catalog during finalization.
The stored order must retain exactly the amount collected and any promised
student-level entitlement. If the downstream fulfilment cannot apply that
exact snapshot, stop for review without inventing a seat or duplicate charge.

## Before opening any option-enabled course family

- Two students on one offer, one selecting a book, without applying it to
  the other. Verify stored client indexes, selected add-on, total, exactly
  two roster seats and only the correct material fulfillment.
- Invalid add-on, changed profile, changed expected total or insufficient
  capacity must not open Stripe.
- Retry the same order with identical inputs; a changed student or option
  under that ID must be refused without writing a duplicate.
- For an approved company-billed checkout, resolve eligibility privately
  per student; test verified zero-payment reservation separately. A sponsor
  invoice failure must not re-seat the student or send a duplicate invoice.
  Until implemented, never fall back to charging retail for a sponsor request.
- A required upload or unsupported profile driver is not a retail order.
  Route it through its existing verified flow instead.
