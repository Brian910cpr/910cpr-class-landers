# OSHA Outreach payment-only checkout

Eight Summit Training Source/HSI course landers feed one checkout. They are text-only and `noindex` until release. The form permits per-student hour, industry and language selections, applies the first selection to other students only when asked, and sends one order for Stripe hosted payment. No calendars, class holds, inventory, certificate records, or supplier purchases are created. MSRP seed: $70 (10-hour) and $150 (30-hour); every catalog row is disabled by default.

## Release gates (not completed by this change)

1. Confirm the eight seeded HSI SKUs, language and course labels in the supplier account. Validate eligibility and disclose NYC restriction. Use only OTIS product photos carrying the Summit Training Source logo in any advertising; these landers intentionally use no product imagery. HSI pricing/creative guide: https://custdocs.osmanager4.com/Selling%20ECare%20HSI%20OSHA%2010%2030.pdf.
2. In an authorized **nonproduction Supabase** environment, apply the migration (isolated `osha_outreach_*` tables). Configure the dedicated Edge function with `OSHA_CHECKOUT_MODE=sandbox`, the actual test Stripe secret `OSHA_STRIPE_SECRET_KEY`, and an HTTPS preview site `OSHA_SANDBOX_ORIGIN` that is not the public domain. Point the preview's checkout JS at that test function. Never copy secret values into source or chat.
3. Create a dedicated sandbox Stripe webhook destination for `checkout.session.completed` and `checkout.session.async_payment_succeeded` at the isolated function's `/webhook` route. Set its signing secret via `OSHA_STRIPE_WEBHOOK_SECRET`. Deploy the isolated function with platform JWT verification disabled so Stripe can deliver; the handler verifies Stripe's signature before processing, and public routes never offer unrestricted database access. Enable all eight catalog rows and `OSHA_SALES_APPROVED=1` **in sandbox only**.
4. Open a lander in the preview, use two controlled test students with different SKU selections, attempt payment with a Stripe test payment method, and replay the signed provider event. Verify Stripe saw one payment for the exact total, the public return shows only paid/pending (no student PII), and the authorized queue has exactly the two correct SKUs, each once. Verify rejection for bad signatures, mismatched amount, replay with wrong Payment Intent, edit/retry idempotency, and unpaid Checkout. The checked-in SQL fixture performs transaction/replay tests without creating any Stripe objects; it is not proof of a provider-signed settlement.
5. Before live sales, verify an authorized operator can see and handle the queue and confirm who checks it. Only Brian, or an authorized staff operator, purchases course access separately from HSI and sends the access instructions after payment. Do not represent access as instant. After sandbox sign-off, production needs its own signing secret, live Stripe credentials in approved environments, exact production Origin, the database migration, enabled verified catalog, and explicit approval to enable `OSHA_SALES_APPROVED=1`. Until then there is no live sale. Keep status and webhook active if later pausing sales; turn the sales flag off.
6. Only after the public production smoke and owner release approval, remove these landers' `noindex`, update site discovery, and handle Google promotion separately. No publish/promotion is part of this change.

## Authorized manual fulfillment

Use the existing authorized LanderWare SQL/admin workflow, not public routes. Read `public.osha_outreach_fulfillment` with the service role and `live=true`; filter `delivered_at is null`. It contains minimum participant name, individual email, exact HSI SKU, order reference, and separate purchased/delivered timestamps. The sandbox rows have `live=false` and must never be fulfilled. Check `purchased_at` before buying to avoid duplicate procurement; mark it after approved HSI purchase, then mark `delivered_at` after verified delivery. No external email or HSI API is automatically called. Review expired unpaid order retention before enabling public sales. Do not include raw Stripe keys, HSI login or access codes in the queue.

## Repeatable sandbox acceptance record

Use a private preview bound to the pre-existing test Stripe account and nonproduction LanderWare environment. No browser or provider test should be aimed at the public origin.

- Open the 10-Hour Construction English preview lander. Verify participant 1 starts at `10:construction:en`. Add participant 2, set `30:general-industry:es`, and confirm the on-page total is **$220.00**. Optionally exercise copying the first choice ($140.00), then restore the mixed selection before submitting.
- Use two authorized, controlled test email addresses (never real students), distinct from one another. In Stripe test mode, finish one payment, verify one paid Checkout Session in USD for 22000 cents, then resend the **same provider-signed event** using the test dashboard or an already authorized test CLI. Do not use an unsigned JSON call as proof. Confirm both webhook deliveries returned 2xx and payment status still reports `paid` without exposing people or emails.
- In the authorized nonproduction SQL console, substitute the test order ID from Stripe metadata (a UUID) and verify counts without reading names or contact fields:

```sql
select o.live, o.amount, o.paid_at is not null as is_paid,
       array_agg(f.hsi_sku order by f.position) as skus,
       count(f.position) as fulfillment_rows,
       count(f.purchased_at) as purchased_rows,
       count(f.delivered_at) as delivered_rows
from public.osha_outreach_orders o
left join public.osha_outreach_fulfillment f on f.order_id=o.id
where o.id='<test OSHA order UUID>'::uuid
group by o.id;
```

- Expected before **and after replay**: `live=false`, `amount=22000`, `is_paid=true`, `{EC-OSHA10CON,EC-OSHA30GENSP}`, exactly two fulfillment rows, zero purchased, zero delivered. Capture the audit result without customer contact details. No fulfillment, supplier purchases, or emails in the sandbox test.
- Independently confirm one unsigned or invalid-signature request receives 400, and no additional fulfillment rows appear. If the exact authorized test Stripe account, preview, database, or signed webhook route is missing, stop here. Local/CI simulation is not a release substitute.
