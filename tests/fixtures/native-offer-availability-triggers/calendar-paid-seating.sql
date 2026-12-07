-- Staging transaction boundary. A service-only prepare_offer_native_order(hold)
-- must promote the exact held identity, attach the native order with the same
-- UUID, and stage validated students. No payment callback may invent a class.
-- Do not deploy this module without that canonical writer and an end-to-end test.
alter table lw_offer_events.offer_hold add column paid_class_session_id uuid;
alter table lw_offer_events.offer_hold add constraint paid_has_canonical_session
  check(state <> 'paid' or paid_class_session_id is not null);

create table lw_offer_events.paid_offer_reconciliation (
  order_id uuid primary key references lw_offer_events.offer_hold(id),
  checkout_id text not null unique,
  payment_intent_id text not null unique,
  received_at timestamptz not null default now(),
  result text not null check(result in ('seating','payment_review','paid')),
  reason text
);
revoke all on lw_offer_events.paid_offer_reconciliation from public, anon, authenticated;
grant select, insert, update on lw_offer_events.paid_offer_reconciliation to service_role;

create function lw_offer_events.apply_offer_paid(p_order uuid,p_provider jsonb)
returns jsonb language plpgsql security invoker set search_path='' as $$
declare
  h lw_offer_events.offer_hold;
  s public.class_sessions;
  r jsonb;
  v_class uuid;
  v_ref text;
  v_pi text:=p_provider->>'payment_intent';
  v_count integer;
begin
  perform 1 from lw_offer_events.publication where singleton for update;
  select * into h from lw_offer_events.offer_hold where id=p_order for update;
  if not found or h.checkout_id is null or h.checkout_create_started_at is null
    or p_provider->>'id' is distinct from h.checkout_id
    or p_provider->>'mode' is distinct from 'payment'
    or p_provider->>'status' is distinct from 'complete'
    or p_provider->>'payment_status' is distinct from 'paid'
    or p_provider->>'client_reference_id' is distinct from h.id::text
    or p_provider->'metadata'->>'landerware_order_id' is distinct from h.id::text
    or p_provider->'metadata'->>'landerware_offer_order_id' is distinct from h.id::text
    or jsonb_typeof(p_provider->'amount_total') is distinct from 'number'
    or p_provider->>'amount_total' is distinct from h.final_cents::text
    or p_provider->>'currency' is distinct from h.currency
    or coalesce(v_pi,'') !~ '^pi_[a-zA-Z0-9]{1,250}$'
    or (h.payment_intent_id is not null and h.payment_intent_id is distinct from v_pi)
  then raise exception 'checkout_evidence_mismatch'; end if;

  if h.state='paid' then
    return jsonb_build_object('status','paid','classSessionId',h.paid_class_session_id,'idempotentReplay',true);
  end if;

  -- Stock loss is a permanent manual review. A provider replay is not an
  -- operator decision and must not take newly restocked units or seat students.
  if exists(select 1 from lw_offer_events.paid_offer_reconciliation x
    where x.order_id=h.id and x.checkout_id=h.checkout_id and x.payment_intent_id=v_pi
      and x.result='payment_review' and x.reason='stock_unavailable_after_release') then
    return jsonb_build_object('status','payment_review');
  end if;

  -- Retain exact paid evidence even if deterministic canonical seating fails.
  -- Expiry may not release it while payment needs reconciliation.
  update lw_offer_events.offer_hold set payment_intent_id=v_pi where id=h.id;
  insert into lw_offer_events.paid_offer_reconciliation(order_id,checkout_id,payment_intent_id,result)
  values(h.id,h.checkout_id,v_pi,'seating') on conflict(order_id) do nothing;
  if h.state='unpaid_released' then
    update lw_offer_events.paid_offer_reconciliation set result='payment_review',reason='hold_already_released' where order_id=h.id;
    return jsonb_build_object('status','payment_review');
  end if;

  -- Exception subtransaction: a failed promotion cannot leave an empty class,
  -- partial seats or a confirmation behind. Transient failures bubble up for retry.
  begin
    v_class:=lw_offer_events.prepare_offer_native_order(h);
    select * into s from public.class_sessions where id=v_class for update;
    if not found or (h.snapshot->>'class_session_id' is not null and v_class::text is distinct from h.snapshot->>'class_session_id')
      or s.course_id::text is distinct from h.snapshot->>'course_id'
      or s.location_id::text is distinct from h.snapshot->>'location_id'
      or s.lead_instructor_id is distinct from h.instructor_id
      or s.resource_id is distinct from h.resource_id
      or s.start_at is distinct from (h.snapshot->>'starts_at')::timestamptz
      or s.end_at is distinct from (h.snapshot->>'ends_at')::timestamptz
      or s.consumption_start_at is distinct from lower(h.occupied)
      or s.consumption_end_at is distinct from upper(h.occupied)
      or s.visibility is distinct from 'public'
      or s.registration_status is distinct from 'open'
    then raise exception using errcode='P7501',message='held_session_mismatch'; end if;
    perform 1 from public.landerware_public_orders
      where id=h.id and class_session_id=v_class and stripe_checkout_session_id=h.checkout_id
        and total=h.final_cents and currency=h.currency and checkout_runtime_version='native-v1' for update;
    if not found then raise exception using errcode='P7501',message='native_order_mismatch'; end if;
    select count(*)::integer into v_count from public.landerware_public_order_students where order_id=h.id;
    if v_count<>h.quantity then raise exception using errcode='P7501',message='native_student_count_mismatch'; end if;
    r:=public.native_checkout_finalize_order(h.id,v_pi,p_provider);
    if r->>'status' is distinct from 'paid' then
      raise exception using errcode='P7501',message='canonical_seating_not_confirmed';
    end if;
    perform 1 from public.landerware_public_orders where id=h.id and status='paid'
      and class_session_id=v_class and stripe_payment_intent_id=v_pi;
    if not found then raise exception using errcode='P7501',message='native_payment_readback_missing'; end if;
    select count(distinct rs.id)::integer into v_count from public.landerware_public_order_students os
      join public.registrations rs on rs.id=os.registration_id and rs.class_session_id=v_class
      where os.order_id=h.id and rs.status in ('registered','confirmed','completed','active');
    if v_count<>h.quantity then raise exception using errcode='P7501',message='canonical_seat_readback_mismatch'; end if;
    update lw_offer_events.offer_hold set state='paid',paid_class_session_id=v_class where id=h.id;
    update lw_offer_events.paid_offer_reconciliation set result='paid',reason=null where order_id=h.id;
  exception when sqlstate 'P7501' then
    get stacked diagnostics v_ref=message_text;
    update lw_offer_events.paid_offer_reconciliation set result='payment_review',reason=v_ref where order_id=h.id;
    return jsonb_build_object('status','payment_review');
  end;
  return jsonb_build_object('status','paid','classSessionId',v_class,'idempotentReplay',false);
end;
$$;
revoke all on function lw_offer_events.apply_offer_paid(uuid,jsonb) from public, anon, authenticated;
grant execute on function lw_offer_events.apply_offer_paid(uuid,jsonb) to service_role;
