-- Test-only receipt; no customer content or production bindings.
CREATE TABLE stripe_sandbox_receipt (event_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, order_id TEXT NOT NULL, amount_cents INTEGER NOT NULL CHECK (amount_cents = 19000));
