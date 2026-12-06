-- Isolated Sandbox test only. This records eligibility, not a delivery.
-- A private worker must recheck replacement booking, consent and live course
-- availability before claiming the one reminder. No sender is installed here.
create table lw_offer_events.sandbox_abandoned_recovery (
 order_id uuid primary key references lw_offer_events.offer_hold(id),
 checkout_id text not null unique check(checkout_id ~ '^cs_test_[A-Za-z0-9]{1,240}$'),
 released_at timestamptz not null default clock_timestamp()
);
revoke all on lw_offer_events.sandbox_abandoned_recovery from public, anon, authenticated;
grant select, insert on lw_offer_events.sandbox_abandoned_recovery to service_role;

create function lw_offer_events.release_sandbox_expiry_with_recovery(p_order uuid,p_provider jsonb)
returns boolean language plpgsql security invoker set search_path='' as $$
declare
  p_checkout text:=p_provider->>'id';
begin
 if p_order is null or coalesce(p_checkout,'') !~ '^cs_test_[A-Za-z0-9]{1,240}$'
    or (p_provider->'livemode') is distinct from 'false'::jsonb
    or p_provider->'metadata'->>'landerware_order_id' is distinct from p_order::text
    or p_provider->'metadata'->>'landerware_offer_order_id' is distinct from p_order::text
    or p_provider->>'payment_intent' is not null
 then return false; end if;
 if not lw_offer_events.release_expired_offer_hold(p_order,p_provider) then return false; end if;
 insert into lw_offer_events.sandbox_abandoned_recovery(order_id,checkout_id)
   values(p_order,p_checkout) on conflict(order_id) do nothing;
 return true;
end;
$$;
revoke all on function lw_offer_events.release_sandbox_expiry_with_recovery(uuid,jsonb) from public, anon, authenticated;
grant execute on function lw_offer_events.release_sandbox_expiry_with_recovery(uuid,jsonb) to service_role;

create view lw_offer_events.sandbox_abandoned_recovery_candidate with (security_invoker = true) as
 select a.order_id,a.checkout_id,a.released_at,h.offer_id
 from lw_offer_events.sandbox_abandoned_recovery a
 join lw_offer_events.offer_hold h on h.id=a.order_id and h.checkout_id=a.checkout_id
 where h.state='unpaid_released' and h.payment_intent_id is null
   and a.released_at>pg_catalog.clock_timestamp()-interval '1 day'
   and (h.snapshot->>'starts_at')::timestamptz>pg_catalog.clock_timestamp()
   and not exists(select 1 from lw_offer_events.paid_offer_reconciliation p where p.order_id=a.order_id);
revoke all on lw_offer_events.sandbox_abandoned_recovery_candidate from public, anon, authenticated;
grant select on lw_offer_events.sandbox_abandoned_recovery_candidate to service_role;
