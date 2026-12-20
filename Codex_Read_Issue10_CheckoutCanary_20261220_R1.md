# Codex Reply — Issue 10 BLS Renewal checkout canary R1

- Timestamp: 2026-12-20 12:48 America/New_York
- Branch: `codex/bls-renewal-checkout-canary-20261220`
- Substantive commit: `a36bdbd07949dd10b271343111b23c39431d0edc`
- Work-item state: `PR_OPEN`
- Persistent-system evidence: `CONNECTED` — the current hosted schema accepted a rollback-only $75 BLS Renewal reservation through the installed native order path. Stripe payment and controlled confirmation delivery were not run or claimed.

## Work performed

- Added a fail-closed migration that binds one reviewed existing BLS Renewal session to a stable native external identity.
- Kept the customer path default-off: the native profile remains inactive, no CTA is published, delivery remains disabled, and no capacity, registration, or message is changed.
- Added source-contract tests guarding the exact session/course/price/backend and default-off boundary.

## Validation

- `node --test tests/bls_renewal_checkout_canary_identity.test.cjs`: 2 passed.
- `git diff --check`: passed.
- Hosted rollback proof: profile resolved to course 359474 at 7500 USD cents; seat state and a synthetic hold resolved; transaction rollback verified no synthetic order, customer, message, profile activation, or session identity persisted.

## Deployment status

Not merged, not deployed, not activated. PR #650 is the narrow release branch.

## Remaining release gate

Run the scoped hosted Stripe test-mode success/replay/failure-or-expiry proof and deliver one confirmation to a controlled inbox. Then apply this identity migration, activate only this profile/session, verify hosted readback, and record rollback. Do not use a live charge for proof without separate approval.

No customer or account-level action was performed.
