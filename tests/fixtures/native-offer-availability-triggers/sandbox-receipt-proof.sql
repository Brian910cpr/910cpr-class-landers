-- Isolated test fixture only, not a production migration.
-- Requires the native hold, paid reconciliation, and existing roster schema.
create table lw_offer_events.sandbox_receipt_proof (
  token_digest text primary key check(token_digest ~ '^[0-9a-f]{64}$'),
  order_id uuid not null references lw_offer_events.offer_hold(id),
  checkout_id text not null check(checkout_id ~ '^cs_test_[A-Za-z0-9]{1,240}$'),
  expires_at timestamptz not null
);
revoke all on lw_offer_events.sandbox_receipt_proof from public, anon, authenticated;
grant select, insert, delete on lw_offer_events.sandbox_receipt_proof to service_role;

create function lw_offer_events.bind_sandbox_receipt_proof(
  p_order uuid,p_checkout text,p_digest text,p_expires_at_ms bigint
) returns boolean language plpgsql security invoker set search_path='' as $$
declare
  h lw_offer_events.offer_hold;
  expires timestamptz;
  current_time_stamp timestamptz := pg_catalog.clock_timestamp();
begin
  if p_order is null or coalesce(p_checkout,'') !~ '^cs_test_[A-Za-z0-9]{1,240}$'
    or coalesce(p_digest,'') !~ '^[0-9a-f]{64}$' or p_expires_at_ms is null then return false; end if;
  if p_expires_at_ms <= floor(extract(epoch from current_time_stamp)*1000)
    or p_expires_at_ms > floor(extract(epoch from current_time_stamp + interval '21 minutes')*1000) then return false; end if;
  expires := pg_catalog.to_timestamp(p_expires_at_ms/1000.0);
  select * into h from lw_offer_events.offer_hold where id=p_order for update;
  if not found or h.state<>'held' or h.checkout_id is distinct from p_checkout or h.expires_at<=current_time_stamp
     or expires>h.expires_at+interval '6 minutes' then return false; end if;
  insert into lw_offer_events.sandbox_receipt_proof(token_digest,order_id,checkout_id,expires_at)
    values(p_digest,p_order,p_checkout,expires) on conflict(token_digest) do nothing;
  return found;
end;
$$;
revoke all on function lw_offer_events.bind_sandbox_receipt_proof(uuid,text,text,bigint) from public, anon, authenticated;
grant execute on function lw_offer_events.bind_sandbox_receipt_proof(uuid,text,text,bigint) to service_role;

create function lw_offer_events.read_sandbox_receipt_proof(p_digest text)
returns jsonb language sql stable security invoker set search_path='' as $$
  select jsonb_build_object(
    'mode','test','checkout',h.checkout_id,'expiresAt',floor(extract(epoch from p.expires_at)*1000)::bigint,
    'status',case
       when w.result='payment_review' then 'payment_review'
       when h.state='paid' and o.status='paid' then 'confirmed'
       when h.state='unpaid_released' then 'expired'
       else 'verifying' end,
    'paymentVerified',h.payment_intent_id is not null,
    'rosterCommitted',h.state='paid' and coalesce(o.status='paid',false)
      and (select count(*) from public.landerware_public_order_students st where st.order_id=h.id)=h.quantity
      and (select count(distinct r.id) from public.landerware_public_order_students st
        join public.registrations r on r.id=st.registration_id
        where st.order_id=h.id and r.class_session_id=h.paid_class_session_id
        and r.status in ('registered','confirmed','active'))=h.quantity)
    from lw_offer_events.sandbox_receipt_proof p
    join lw_offer_events.offer_hold h on h.id=p.order_id and h.checkout_id=p.checkout_id
    left join lw_offer_events.paid_offer_reconciliation w on w.order_id=p.order_id and w.checkout_id=p.checkout_id
    left join public.landerware_public_orders o on o.id=h.id and o.class_session_id=h.paid_class_session_id
    where p.token_digest=p_digest and p.expires_at>now()
$$;
revoke all on function lw_offer_events.read_sandbox_receipt_proof(text) from public, anon, authenticated;
grant execute on function lw_offer_events.read_sandbox_receipt_proof(text) to service_role;
