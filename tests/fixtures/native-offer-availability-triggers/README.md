# Native offer availability triggers (candidate, not deployed)

Install only with the verified hold-first path and a private background consumer.
The candidate SQL is deliberately outside the production migration directory.

| Transition | Trigger | Publishing behavior |
| --- | --- | --- |
| Checkout commits its hold | Order insert | Recompute current offer alternatives and shared seat counts. Suppress competing same-course/day starts and incompatible overlapping resources, not unrelated options. Do not publish a provisional class. |
| Stripe Checkout URL attaches | No new invalidation if hold and deadline unchanged | Hold was already counted. |
| Verified payment commits | Order status changes to paid | Recompute from the one canonical paid anchor and keep the same offer URL while seats are available. Do not treat a success-page visit as payment. |
| Hold becomes due | Private worker with exclusive fenced claim | Check Stripe; expire the open session and retrieve state again. Pending, failed, or unknown results do not release the hold. |
| Confirmed unpaid release commits | Order or generated session state changes | Recompute from fresh capacity, calendar and conflict facts; do not restore a prior snapshot. |
| Scoped anchor is changed or cancelled | Class update | Recompute current availability from its old and new intervals on moves (or rebuild the scoped offer set). |

The queue coalesces changes per internal class session and increments a generation
inside the same transaction. A worker selects dirty rows, rebuilds from current
LanderWare data, and acknowledges only the exact generation after successful
publication. Serialize publishing across the web, calendar and CSV to prevent an
older build from overwriting a newer one. If reconstruction needs knowledge of a
previous interval, rebuild the whole scoped offer set instead of reading just the
updated class. Revalidation on checkout remains authoritative. Nothing stored in
the queue is a public inventory or customer contact record.

The expiration helper requires production adapters for fenced claims, authenticated
Stripe reads/expiry and a compare-and-set release/finalization under the same lock
used by the webhook. Missing Stripe IDs (including ambiguous creation attempts)
are not automatically released. Before activation, establish how a checkout intent
is durably bound into the Stripe session, and reject expired-unpaid proof if a separate
payment has been recorded. Verify the independent expiry job, payment-webhook race,
expiry/paid-slot retention, and three publication consumers in staging. The
current installed release function is not provider-confirmed and is not replaced
by these triggers. Do not enable the public API, change hold TTLs, or submit a live
charge from this candidate.

Run npm ci and node --test *.test.mjs. This suite uses a local PostgreSQL WASM
instance and mock provider responses. It does not call production or Stripe.

## Calendar-owned base-fee pilot adapters

Apply `calendar-hold-first.sql` after the existing migration and publication schema in isolated Postgres. It reserves by trusted published offer without a class ID and invalidates the shared publication immediately. `offer-payment-bridge.mjs` gives Stripe the committed amount and checks the exact provider binding before calling back to the calendar. No browser-provided fee is authoritative. Tested with local PostgreSQL and mock Stripe.

Not connected to a live route. Before any deployment, the canonical publisher must stage and publish one complete current offer revision atomically, source writes must invalidate that same revision, and the payment adapter must implement durable create-intent/checkout binding, exact-provider closure and transactional paid class plus roster insertion. All writers must lock the publication revision before locking a hold. Do not confirm a seat from a provider event alone, auto-release an ambiguous attempt, or use these adapters as a new checkout for every family. First prove the approved base-fee Heartsaver offer in a non-production end-to-end run; afterward reuse the same payment path with each family's authoritative quote and profile.

The private `calendar-provider-lifecycle.sql` adapter adds durable creation intent, a write-once checkout binding, and exact expired/unpaid release. An unknown outcome keeps the hold protected. Wire these to authenticated Stripe reads and to the canonical paid-seat transaction before activating. This is not a deploy.

### Private base-fee checkout intake

Run `calendar-checkout-intake.sql` after the provider lifecycle fixture.
The service-side pilot entry function accepts only payer contact and the
base-fee student roster (no add-ons or discount inputs). It validates and
snapshots them in the same transaction as the calendar offer hold. It returns
only the hold UUID; customer data does not go into publication or Stripe
metadata. Retry with the same UUID requires matching normalized details.

The paid-seating test consumes this snapshot through a **stand-in** writer.
Before production use, wire the trusted publisher, server endpoint,
verified payment adapter and canonical seat writer; prohibit the raw hold
entry point in customer traffic, define bounded retention for abandoned
intake, and exercise the actual sandbox checkout and finalizer. No
production migration or route activation is included.

### Projecting a verified BLS Initial payment into native-v1

The order projection writes the bound native order and normalized students
only after verified payment, with the same order ID and Stripe session.
It requires the canonical writer to supply the exact locked class and
checks its occupancy before adding the native hold. It does not create an
anchor, publish an offer, or run the availability engine. In the ordinary
fixture tests the class writer, seat-state function and finalizer are
stand-ins. The optional rehearsal uses the actual finalizer with synthetic
rows and a simulated canonical class writer and seat-state function:

```sh
LW_VERIFIED_FINALIZER_SQL=/path/to/reviewed-finalizer.sql node --test rehearse-installed-finalizer.mjs
```

Run this only on the disposable in-process database. Success proves native
order/customer/registration/outbox interoperability, not live authority,
provider settlement, or a production release.

Heartsaver First Aid/CPR/AED (209809) now uses the same paid-order
projection as BLS Initial. It is accepted only for the exact canonical course,
approved instructor, reviewed Shipyard scope, approved price and duration, and
verified physical capacity. The optional rehearsal also proves the missing
and disabled scope cases stay in review before a successful synthetic run.
This is not the corporate Maxim path, CPR/AED-only, blended, or Pediatric.

The installed-finalizer rehearsal now also runs the paid canonical session
writer. The publisher must supply and invalidate its exact promotion grant;
the fixture grant and classroom resource are synthetic. The writer checks
for a newly overlapping class, preserves existing anchors, and materializes
a canonical class plus workspace only during verified paid processing. A
separate unverified or revoked grant is never sufficient to open a class.
No live resource configuration, publisher, Stripe endpoint or URLs are
created by this fixture.

The narrow Heartsaver calendar-to-payment test runs one authoritative-source
fixture through an atomic publication of web, calendar and CSV, a stable
offer ID, intake/hold, provider binding, paid session creation and native
roster/outbox. The publication adapter rejects mixed active course ledgers;
it is not a production multi-family worker. The published registration URL
is a contract example, not a deployed route. A production calendar/availability
worker must invoke the adapter with a real verified revision and call the
withdrawal hook in the same transaction as new blockers.

### Staging checkout transport

The test-only transport reads the exact calendar publication without holding
a seat, then sends the submitted offer and student details to the private
atomic calendar intake. It forwards only the committed amount to Stripe.
Opening a link cannot create a hold or contact Stripe. The callback requires
verified webhook input and then retrieves exact test-mode provider evidence
again. Mock transport tests cover stale/missing availability, same-origin
submissions, an ingress admission guard, price handoff and replay. The
isolated adapter has no production routing, credentials or environment.

### Canonical class source fence (isolated)

The canonical class write trigger bumps the same publication revision in the
transaction that inserts, moves or cancels operational classes. New overlapping
classes revoke affected promotion grants even when private. A paid offer's
own exactly matched class insert does not revoke its own grant. No historical
or unrelated record changes affect grants. The paid writer takes its canonical
table lock without waiting while it holds the publication fence; busy writes
are recorded for paid review and must be retried only after fresh readback.
This does not cover external calendar blocker imports, instructor calendar
changes, or resource/qualification mutations. Production writer roles, the
worker, multi-connection race tests and operational recovery still need proof.

The same finalizer rehearsal can use two clients against a fresh, local
PostgreSQL 17.6 cluster, with the optional `embedded-postgres@17.6.0-beta.15`
module installed in a temporary directory. Run as a non-root OS user:

```sh
LW_EMBEDDED_POSTGRES_MODULE=/absolute/path/to/embedded-postgres/dist/index.js \
LW_VERIFIED_FINALIZER_SQL=/path/to/reviewed-finalizer.sql \
  node --test rehearse-installed-finalizer.mjs
```

The cluster accepts loopback only, uses generated disposable credentials and
is shut down after the test. No external database DSN is accepted. The
extra concurrency cases require this optional mode and are skipped in WASM.
They cover the busy writer payment retry, single seating, and rejecting a
publisher with a revision made stale by a committed private class.

### Bounded recovery from concurrent schedule writes

Install `paid-review-retry.sql` after paid seating, only in isolated staging.
The private worker commits a one-row claim before reading Stripe, checks live
provider evidence through the existing payment bridge, and retries the same
idempotent calendar transaction. Only the exact busy-writer review reason is
eligible. Three attempts back off; exhausted or permanent failures remain for
manual review. No retry creates a new payment, expires a hold, or releases seats.
`paid-review-operator-view.sql` follows the retry schema in isolated staging.
It exposes only an internal order ID, a coarse reason and the attempt count
to the service role. Exhausted busy-writer reviews appear after the final
backoff; permanent paid failures appear immediately. Settled orders leave
the queue. The disposable `paid-review-operator-view.test.mjs` exercises the
exact claim routine and checks that anonymous and authenticated callers are
rejected. A private scheduler and operator notification still need to be
wired before production; this fixture sends nothing.

### Optional real Stripe sandbox readback and expiry

With a dedicated, authorized Stripe sandbox, provide `LW_STRIPE_SANDBOX_KEY`
through the secret environment and run `node --test rehearse-stripe-sandbox-expiry.mjs`.
The test rejects live keys and live Checkout Session IDs before requesting
Stripe. It uses a synthetic $95 hold, verifies the exact open session is
reused, expires it, and confirms no payment. It sends no customer data. It
uses an in-memory hold and does not prove paid settlement, a real customer
seat, or live scheduling authority. Without a test key the case skips;
never count a skip as a passing sandbox test. Production is not involved.

## Verified Stripe callback dispatch (staging only)
Call `dispatchVerifiedOfferEvent` inside the shared Stripe webhook **after**
raw-body signature and account verification, but before the existing public
order or retail lookup. A native offer has a committed hold before any
`landerware_public_orders` row exists. Never fall through to a different
order handler when the offer marker is present, even if it is malformed.
The dispatcher handles immediate and asynchronous success through the same
provider re-read and canonical paid writer. Pending or expired events do not
release inventory. A provider or binding race remains retryable, while an
acknowledged payment review must already have a durable record. The worker
still owns safe expiry and alerts for unresolved reviews. The dispatch logic
is shared across courses; this staging rehearsal opens only the verified
Heartsaver-shaped fixture and does not activate any course in production.

### Hosted webhook v16 insertion, staging only

The three-part check is the installed raw signature verification, an exact
sandbox Stripe account read, and a bound $95-per-seat Heartsaver hold.
The adapter reserves offer-marked events for its own branch even when
disabled or when storage is unavailable; existing non-offer branches are
unchanged. A candidate overlay guards the insertion against source drift.
No incoming event authorizes seat creation without independent Stripe
readback and transactional LanderWare settlement.

Run `node --test hosted-offer-callback.test.mjs offer-webhook-dispatch.test.mjs`.
To exercise the actual v16 handler's source, also run
`LW_EXACT_V16_SOURCE=/path/to/verified-installed-index.ts node --test hosted-offer-overlay.test.mjs`.
The latter uses a signed synthetic event and replaces DB/provider calls;
it does not deploy the function or test live account permissions. Do not
install until a scoped service-only connection supplies exact account-bound
Stripe retrieval, private hold lookup and atomic payment finalization.

### Private staging bindings

The callback adapter uses a dedicated sandbox credential to read its own Stripe
account, then retrieves the exact test Checkout Session with the same key and
no connected-account override. The private database connection reads only the
matching hold and passes verified evidence to the existing atomic paid writer.
Do not acknowledge settlement unless that writer returns a committed seat or a
recorded review. The connection must resolve after commit. The restricted key
needs access to read the account and Checkout Session; verify those permissions
in the isolated runtime before any hosted smoke test.

Run `node --test hosted-offer-staging-bindings.test.mjs`. The API and database
are mocked in this suite. No hosted deployment, live credentials, or customer
traffic changes are included.

### Full loopback rehearsal with the installed webhook

Set both `LW_EXACT_V16_SOURCE` and `LW_VERIFIED_FINALIZER_SQL` to local,
read-only snapshots and run `node --test rehearse-installed-finalizer.mjs`.
This connects the exact signature verification code, account-bound Stripe
response adapter, private hold and settlement bindings, and installed native
finalizer in one synthetic run. The test drives the offer HTTP handlers,
rejects a changed signed body, replays a paid event, and verifies one class,
two seats and two confirmation records in the current Heartsaver fixture.
Historical single-seat captured replay remains separate. The Stripe API
responses in this synthetic mode are mocked.
Use the optional embedded PostgreSQL mode for real database and concurrency
checks. This is not a hosted browser test. Do not commit runtime snapshots or
connect to a production database for this rehearsal.

### Existing 1-2-3 page offer preview (base fee only)

`offer-123-preview.mjs` renders a staging copy from the actual existing
register page. It strips the live API, analytics and static company-code data,
loads a validated same-origin offer, accepts up to its available seats and
sends only the base-fee intake contract. Redirects must be to Stripe test
Checkout. Company/promo and add-ons are explicitly unavailable here, not
silently accepted. Compute and hold price remain authoritative server-side.
This UI fixture does not include a hosted registration status view or a live
capability change; do not deploy it as the customer route.

Run `LW_REGISTER_SOURCE=/path/to/checkout/index.html node --test offer-123-preview.test.mjs`
using a reviewed local copy of `docs/register/index.html` to exercise the layout
overlay, student count, selector-to-offer contract and test-only redirect.


### Operator gate: one hosted Stripe Test payment, two seats

This mode starts from the same module functions as the 1-2-3 browser form
and runs a real hosted payment against a disposable roster. It is not a
click-through of the rendered form and never writes to the public roster.

1. Provision an isolated Stripe CLI profile through the account owner's
   secure sign-in / device approval. Confirm the intended sandbox **before**
   opening a Checkout Session. Do not use a live credential, print a secret
   or pass secrets in chat, command arguments, test logs or the repository.
   A dashboard sign-in is not, by itself, an authorized CLI profile.
2. In a disposable workspace, install the fixture's npm dependencies and
   obtain private read-only copies of the installed Stripe registration
   webhook and native SQL finalizer. Set LW_EXACT_V16_SOURCE,
   LW_VERIFIED_FINALIZER_SQL, LW_STRIPE_CLI_BINARY, LW_STRIPE_CLI_HOME,
   LW_STRIPE_SANDBOX_ACCOUNT (the independently verified Sandbox account),
   LW_STRIPE_TEST_URL_FILE (a new path in a private local directory), and
   LW_REGISTER_SOURCE (absolute path to `docs/register/index.html` from the
   checkout under test). The forwarding run rejects a missing registration
   source rather than falling back to the API-only preview.
3. Set LW_STRIPE_FORWARD=1 and run:

   `node run-forwarded-sandbox.mjs`

   The wrapper verifies the account and test mode, starts the official
   Stripe CLI listener on loopback with that profile, and passes the
   ephemeral signing secret directly to the disposable rehearsal. No
   public endpoint, credential change, or manually copied secret is needed.
   It refuses to report success unless the exact named delivery-and-roster
   test passes; an exit code of zero with no matching test is not evidence.

   No operator-supplied database connection string is accepted; the runner
   creates the database. The harness rejects missing or incompatible webhook
   source before starting the payment, and accepts forwarded notices only for
   this run's checkout and order. Captured-event replay cannot be enabled
   simultaneously.
4. Use the URL file only in the private test session. On Stripe Checkout,
   confirm explicit Test/Sandbox indication and the $190 total first; use
   only a Stripe test card and synthetic identities. Do not open a live
   Checkout URL or use a real card. A test success page is not proof.
5. Save only sanitized checks: one automatic signed Test event that was
   independently re-read in the verified Sandbox, one paid $190 order, one
   class, exactly two seats and two pending confirmation records. Verify that
   the read-only receipt says verifying before the callback and confirmed
   only after seating. The harness replays the same signed delivery through
   the isolated copy of the installed webhook and checks that no duplicate
   seats or confirmations were written. A mock CLI rehearsal is not hosted
   payment proof; this operator run also does not prove rendered form clicks.
   Record any skips and no production changes. Expire an open unpaid test
   checkout if the run ends before payment; do not modify a live session.

### Reproducible checkout acceptance

Use one pinned commit for the fixture entry point, all relative SQL and JS
dependencies, and the rich registration HTML. Don't overlay a new test onto
a prior fixture directory: different return-cookie or transport contracts can
fail before the behavior under test. Keep the private installed-function
snapshots separate and record which version was read. Remove them after the run.
Ordinary fixture CI does not execute `rehearse-installed-finalizer.mjs`.

In a clean disposable workspace without any Stripe forwarding, provider
credentials, captured event or replay mode, run the named synthetic cases
against the exact read-only finalizer snapshot:

- `node --test --test-name-pattern='calendar publishes the same selectable Heartsaver offer' rehearse-installed-finalizer.mjs`
  verifies a missing, wrong, inactive or undersized reviewed room and a disabled
  pilot publish no bundle. An eligible synthetic room produces one common
  register URL across the web, calendar and CSV; its held offer seats in the
  isolated roster only after payment evidence.
- `node --test --test-name-pattern='signed Sandbox receipt seats two Heartsaver' rehearse-installed-finalizer.mjs`
  verifies no recipients before a verified payment receipt, exactly the two
  submitted student addresses in the pending confirmation queue after commit,
  and no new messages on replay. A separate payer gets no student email unless
  listed as a student. This is ordinary course behavior, not the pool event's
  primary-contact-only policy.

An actual browser acceptance still requires the rich form, independently
verified Sandbox event and amount, committed roster readback, and authenticated
return to the staging site. Queued email is not delivery; use a designated
isolated mail sink if testing delivery. Record these results separately.

## Release gates for shared offers and checkout

Use one LanderWare admission/revision boundary for the customer selector, exact
session route, Sessions calendar and Live Offers CSV. A test adapter with no
revision read is a standalone fixture only, not a releasable integration. Read
the current source/published revision after reading the candidate snapshot. If
the source is ahead or the read is older than the now-published revision, do not
serve the old rows from cache. In isolated acceptance, verify all three formats
stop serving an invalidated offer, then reopen only the alternatives the new
authoritative revision actually offers.

Keep the evidence separate:
- Stripe's hosted Sandbox page accepted a $190 two-student Heartsaver payment;
  manual replay seated two students in one isolated class without duplicates.
- The private signed-event rehearsal reached the exact installed seating logic.
  Neither rehearsal is evidence of automatic hosted Stripe delivery.
- Before changing a public register button, require an actual signed Stripe
  Sandbox delivery, matching Stripe payment, one committed LanderWare class/roster,
  no duplicates on replay, and independently verified withdrawal/release across
  all offer surfaces. Then exercise the customer entry with no live test charge.
- Until a path is verified, preserve customer-visible dates and the existing
  request-only fallback; never label that fallback as payment or confirmation.
  Update the Marblism Live Class Offers reference only after verifying its live
  CSV and exact customer registration links.
