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

1. The scheduler supplies a tenant-scoped offer keyed by canonical client,
   published location, exact course and start instant, plus current duration
   and the normalized occupied interval. The opaque public selector is
   only a locator, not authorization, a session ID, or a secret. The claim
   endpoint must resolve it to a current authoritative candidate, including all
   anchor, bookend, cleanup and blocking constraints; possession of the selector
   is never enough. Never send the admission object to clients.
2. Under a transaction, lock/check both instructor and room across competing
   intervals, checking the canonical facts and claiming against the current
   calendar/occupancy revision. The scheduler already selected qualified
   coverage when it published a bookable offer; do not ask the customer or
   rerun instructor selection in checkout. Consume that existing evidence
   under lock and pass its current revision as a separate input. Canonical
   setup and cleanup both form part of occupancy and must be covered by instructor
   qualification and availability. Evidence completeness and validity must be established
   by the authoritative adapter, not accepted from a client. If the coverage
   revision changes during claim, fail closed and recalculate.
3. Under those locks, persist an expiring **reservation hold**, not a new
   class, enrollment, or confirmation. Bind the exact priced course, client, location, student count,
   instructional and occupied bounds. Verify and protect qualified coverage and
   physical room capacity under the resource locks, but do not assign a final
   instructor to a nonexistent class. A provisional staff/room allocation is
   private and may move only with an atomic coverage and collision recheck.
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
4. Open Stripe Checkout only after the hold is committed. Record a durable
   provider request key before making the external call, and replay identical
   parameters with that same key if the response is lost. Do not initiate a
   provider create request after the local hold window; reconcile any
   ambiguous opening first, because a provider session may already exist.
   Repeat binding is safe only for the same intent, attempt, and provider
   session. If verified payment arrives before authoritative binding, defer
   processing without marking that event consumed. The webhook must retain it
   for durable processing or return a retryable failure, never acknowledge
   and lose it. An event alone cannot establish the provider binding.
   The server finalizes
   only against verified payment (or an explicitly authorized zero-due order),
   never a redirect or webhook metadata alone. Under the same resource/seat
   locks, claim the provider event idempotently, verify order, amount and
   currency, attach to an exact compatible existing occurrence or create
   exactly one occurrence, finalize the instructor assignment, then attach the
   enrollment(s). At this point the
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

The person-facing reference is `YYYYMMDD-HHMM-CourseNumber-ClientID-LocationID`
in the canonical location time zone. The owner examples are
`20261201-1000-210549-910CPR-4018`, `20261201-1000-210549-GE-ACE`, and
`20261201-1000-210549-PSG-ILM`. These are fixture labels, not offers for
purchase or evidence of any client's venue mapping.

`native-offer-handoff.mjs` uses the opaque, versioned locator
`/register/?offer=lw-offer-v2-…`. It hashes the canonical client, published
location, course and exact start instant as separate components. The instant
disambiguates Eastern fall-back times without relying on the human label.
Instructor, room allocation, end time and anchor classification are not part
of this business identity. Use a distinct location ID only where customers
are actually selecting different locations. Trusted snapshots must still agree
on exact duration and consumption bounds. A changed price, duration, or scope
must refresh/revalidate the quote and must not mutate an already held order.

The link and email never need to expose client identifiers, private locations
or staff. The server must scope lookup to the authorized client and venue,
reject duplicate/ambiguous canonical rows, and reject out-of-scope refs even
if the caller knows a valid ID. This test-only adapter requires a trusted
authorized client and verifies capability for the exact client/location;
customer subscription/access control and the transactional adapter are not
implemented here. The handoff does not share a URL with existing `session=`.

The read-only fixture does not own a transaction, publish an offer, advertise
a live URL, enable payment, create a seat hold, or modify the incumbent checkout.
The real deployed generic resolver is a separate integration target. Evaluate
existing native leases before adding a second mechanism. Do not use its dynamic
model route as a read-only probe without review: it can release abandoned
checkout state.

## Isolated hold/payment transaction witness

Read-only production schema inspection confirmed `organizations.id` and
`locations.id` are UUID columns. Use real canonical IDs; the readable labels
are not looked up as database IDs and no integer directory is needed.

`node --test tests/native-offer*.test.mjs` (Node 24) includes a local SQLite
fixture using temporary files, transactions, and separate writers. It proves the
intended invariant on the fixture: hold before class creation, same-slot seat
capacity, same-resource overlap exclusion, provider-payable grace, no class on
unpaid expiry, and exactly-once class/enrollment/outbox for verified payment.
No Stripe call, live order, or production storage is involved. This fixture is
not the deployed transaction or a substitute for testing the PostgreSQL
implementation and real provider event handling.

## Stripe cutoff is not proof of expiry

Stripe requires hosted Checkout `expires_at` to be at least 30 minutes after creation. At the 15-minute LanderWare boundary an isolated worker must retrieve the persisted session, attempt manual expiration if it is still open and unpaid, and re-retrieve after an ambiguous response. Keep the hold if the resulting state cannot be established, including when Checkout is complete but payment is in flight. A provider-reported paid state routes to the existing settlement verifier; it does not confirm a seat. Release only after an exact authenticated expired/unpaid result with recovery disabled. Apply release under the same order and resource locks, rechecking the persisted provider binding and payment state, then recompute inventory. Do not enable recovery links or reusable Payment Links for this path.

The pure draft expiry adapter is sandbox-only and takes injected read/expire methods; fixture tests do not call Stripe. It neither implements a timer nor deploys a route. Verify this against a protected sandbox, including a payment racing manual expiration, before customer-facing activation.

Stripe API references: [create](https://docs.stripe.com/api/checkout/sessions/create), [expire](https://docs.stripe.com/api/checkout/sessions/expire), [session state](https://docs.stripe.com/api/checkout/sessions/object).
