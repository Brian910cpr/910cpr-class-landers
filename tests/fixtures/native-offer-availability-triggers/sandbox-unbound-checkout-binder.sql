-- Disposable rehearsal only. The private recovery worker must establish exact
-- Stripe account/mode/amount/reference evidence before calling this binder.
-- This table is not a production queue or a permission to mutate live holds.
create table lw_offer_events.sandbox_unbound_checkout_lease (
  order_id uuid primary key references lw_offer_events.offer_hold(id),
  token uuid not null,
  lease_until timestamptz not null
);
create function lw_offer_events.attach_recovered_sandbox_checkout(
  p_order uuid, p_token uuid, p_checkout text
) returns jsonb language plpgsql security invoker set search_path='' as $$
declare h lw_offer_events.offer_hold;
begin
  if p_token is null or p_checkout is null or p_checkout !~ '^cs_test_[a-zA-Z0-9]{1,250}$' then return null; end if;
  perform 1 from lw_offer_events.publication where singleton for update;
  if not found then return null; end if;
  select * into h from lw_offer_events.offer_hold where id=p_order for update;
  if not found or h.state<>'held' or h.checkout_create_started_at is null
    or h.expires_at>pg_catalog.clock_timestamp() or h.payment_intent_id is not null
    or (h.checkout_id is not null and h.checkout_id<>p_checkout) then return null; end if;
  perform 1 from lw_offer_events.sandbox_unbound_checkout_lease
    where order_id=p_order and token=p_token and lease_until>pg_catalog.clock_timestamp() for update;
  if not found then return null; end if;
  if h.checkout_id is null then
    update lw_offer_events.offer_hold set checkout_id=p_checkout where id=p_order returning * into h;
  end if;
  return pg_catalog.jsonb_build_object('orderId',h.id,'checkoutId',h.checkout_id);
exception when unique_violation then return null;
end;
$$;
revoke all on lw_offer_events.sandbox_unbound_checkout_lease from public,anon,authenticated;
revoke all on function lw_offer_events.attach_recovered_sandbox_checkout(uuid,uuid,text) from public,anon,authenticated;
grant select,insert,update,delete on lw_offer_events.sandbox_unbound_checkout_lease to service_role;
grant execute on function lw_offer_events.attach_recovered_sandbox_checkout(uuid,uuid,text) to service_role;
