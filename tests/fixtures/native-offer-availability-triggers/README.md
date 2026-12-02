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
