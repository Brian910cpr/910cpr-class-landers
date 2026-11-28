# Native offer claim: admission policy draft

This change is deliberately inert: no function route, deployment, database
migration, published JSON, checkout link, or email is added. Run
`node --test tests/native-offer-admission.test.mjs` to exercise the reference
policy. It only admits synthetic test mode. An admission is not a hold.

## Why this path

The incumbent appointment container governs where a prospective student can
land, while its scheduled occurrence owns enrollment. Preserve that separation,
but let a qualified instructor's LanderWare availability own candidate discovery
without cloning the incumbent's container. Keep the canonical course, room,
instructor qualification, occurrence, registration and payment relationships
separate. Existing concrete-session checkout and hard-coded skills checkout
remain untouched. Actual authoritative prices and course assignments are not
inferred from the test fixtures.

## Server boundary

1. The scheduler supplies approved private offer identity, exact UTC start and
   end, and the normalized occupied interval. The opaque public selector is
   only a locator, not authorization, a session ID, or a secret. The claim
   endpoint must resolve it to a current authoritative candidate, including all
   anchor, bookend, cleanup and blocking constraints; possession of the selector
   is never enough. Never send the admission object to clients.
2. Under a transaction, lock/check both instructor and room across competing
   intervals, checking the canonical facts, fresh covered calendar/occupancy
   revision, qualification and course policy. Run admission against that
   authoritative state and pass its locked revision as a separate input. Canonical
   setup and cleanup both form part of occupancy and must be covered by instructor
   qualification and availability. Evidence completeness and validity must be established
   by the authoritative adapter, not accepted from a client. If the coverage
   revision changes during claim, fail closed and recalculate.
3. Under those locks, persist an expiring **reservation hold**, not a new
   class, enrollment, or confirmation. Bind the exact priced course, student
   count, instructional and occupied bounds, and canonical instructor and room.
   An existing occurrence may supply a capacity target; a new time does not
   require an occurrence ID. Never require the customer or checkout route to
   decide anchor, adjacent class, or open day. A valid hold counts against the
   same resources and capacity as a future class, and overlapping claims cannot
   both succeed. Compatible holds may share the same exact prospective class
   and must count toward its capacity; equality of clock time alone is not
   sufficient. A retry for the same intent reuses the hold; a changed intent
   does not. Expiry or cancellation of a conclusively unpaid hold triggers
   inventory recalculation and leaves no empty class or enrollment. A hold
   can outlive the pre-claim calendar lease, but an admission alone cannot.
4. Open Stripe Checkout only after the hold is committed. The server finalizes
   only against verified payment (or an explicitly authorized zero-due order),
   never a redirect or webhook metadata alone. Under the same resource/seat
   locks, claim the provider event idempotently, verify order, amount and
   currency, attach to an exact compatible existing occurrence or create
   exactly one occurrence, then attach the enrollment(s). At this point the
   scheduling system can record that the resulting class joined an existing
   anchor, filled an adjacent slot, or became the first class of an open day.
   Save confirmation and deduplicated customer/instructor outbox rows in the
   same transaction as the enrollment. Do not release a hold while the provider
   can still accept payment. If payment arrives after release or cannot safely
   be fulfilled, surface a reconciliation/refund exception without confirming
   a seat or silently selling a conflicting slot. Never expire a valid paid
   seat based on the earlier inventory lease.
5. In a protected test environment, prove competing claims, duplicate/reordered
   events, failed and delayed payment, cancellation/expiry, no duplicate emails,
   and no private record disclosure. Then verify the actual customer entry and
   notification with test transactions before enabling production. Until that
   proof and separate release, maintain existing request-only behavior wherever
   no owned checkout exists.


## Release checks for the hold-first lifecycle

- For a seated class: before payment, one hold and no additional enrollment.
  After payment, one enrollment on the same occurrence, no duplicate class.
- For an adjacent or open-day offer: before payment, no new occurrence or
  enrollment. After payment, one correctly assigned occurrence and the enrollment.
- For expired or canceled unpaid selection: no occurrence, no enrollment or confirmation;
  inventory becomes selectable again only after the payment path is closed.
- Two compatible paid orders racing for one prospective class create at most
  one occurrence and only enroll within shared capacity. Competing overlapping
  courses cannot both admit on the same constrained instructor or room.
- Duplicate or reordered verified events and a customer return page cannot
  create a second occurrence, enrollment, or confirmation.
- Replacement leaves the current concrete-session checkout and issued links
  usable until the native transition has passed protected end-to-end proof.

## Offer ID handoff fixture

`native-offer-handoff.mjs` documents a single opaque locator shape in code:
`/register/?offer=lw-offer-v1-…`. The locator stays the same as a scheduling
candidate becomes anchored or adjacent; course, exact instructional bounds,
instructor or room changes produce a different locator. It never shares a URL
with the existing `session=` path. Resolve only from the current server-side
index and return no private identities or scheduling evidence. Pricing and
coverage are checked against the looked-up record, not browser fields.

The read-only fixture does **not** own a transaction, publish an offer,
advertise a live URL, enable payment, create a seat hold, or modify the
incumbent checkout. The exact Dec 1, 10 a.m. HeartCode BLS course/date example
uses synthetic qualification, room and price evidence. The real
`public-registration` deployment's generic resolver is a separate integration
target: existing native leases must be evaluated before adding a second
mechanism. Do not use its dynamic model route as a read-only probe without
review: the deployed resolver can release abandoned checkout state.
