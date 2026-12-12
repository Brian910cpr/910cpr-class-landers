# Heartsaver 209809 cutover checks

Scope: in-person Heartsaver First Aid CPR AED, $95 per seat, one shared checkout. This checklist does not authorize deployment, production test charges, claims about other course families, or widening resource/calendar access.

## Live comparison, 2026-12-07

The active `public-registration` function was v24, and `stripe-registration-webhook` was v16. The former's session lookup accepts existing numeric and `lw-<UUID>` identifiers and uses public/open inventory; it does not admit `lw-offer-v2-…` IDs. Its generic checkout remains a separate route. The latter has Stripe signature verification and existing retail/skills/pool handlers, but neither live function is wired to the fixture's `lw_offer_events` offer ledger. Only the main Supabase environment was listed. These are read-only observations, not a public status probe or a successful checkout.

## Order of operations

1. In the approved Stripe Sandbox, load the exact richer registration form with a verified Heartsaver offer ID and two synthetic students. Confirm the locked server total is $190 before sending it to hosted Checkout. Use the isolated operator runner; retain a private provider event identifier and the exact two-seat roster result. No production endpoint, live keys, or manual webhook replay as a substitute for automatic first delivery.
2. Before any cutover, independently confirm a verified Room B binding/capacity, instructor eligibility, fresh private busy-only evidence over the full instruction and cleanup interval, and readiness of the exact pilot routes and service identities. These must come from authoritative records, not test fixture defaults.
3. Keep current numeric/UUID session handling, corporate billing, old webhook paths, and existing request links intact. A separately gated server path can admit an exact Heartsaver offer ID only after a fresh lookup. It must not silently fall back to an Enrollware slot, the captured email flow, a different course, or a client-stated price.
4. Check the same exact offer in calendar, web, CSV, and quote. Confirm one 15-minute hold removes incompatible links without removing valid alternatives. Confirm verified payment creates one class, the intended seats and one confirmation per student; failure and expiry restore only times still supported by the source. Rollback turns off the pilot without removing real dates or unresolved-payment reconciliation.
5. Only after the gated route and readback are verified: switch the corresponding real offer actions, then verify all participant-facing links. Do not update the Marblism contract with a draft URL or advertise other courses as bookable from this single test.
