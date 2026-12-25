-- Staging-only bridge. The canonical writer must already have locked and
-- attached/promoted the exact held class inside the verified paid transaction.
-- This module never creates a class or changes existing native orders.
create function lw_offer_events.project_paid_native_order(
  p_order uuid,p_class uuid
) returns void language plpgsql security invoker set search_path='' as $$
declare
  h lw_offer_events.offer_hold;
  s public.class_sessions;
  a lw_offer_events.offer_checkout_intake;
  v_unit integer;
  v_seats jsonb;
  v_course_key text;
  v_profile text;
  v_public_course text;
  v_scope_cap integer;
  v_scope_unit integer;
  v_scope_instructor uuid;
  v_option jsonb;
  v_promo_indexes integer[];
  v_promo_cut integer;
  v_promo_unit integer;
  v_promo_total integer;
  v_promo_uses integer;
  v_promo_inserted boolean:=false;
  v_discount integer:=0;
begin
  -- Same lock order as apply_offer_paid. Match the installed native finalizer's
  -- class-before-native-order ordering after acquiring the calendar fence.
  perform 1 from lw_offer_events.publication where singleton for update;
  select * into h from lw_offer_events.offer_hold where id=p_order for update;
  if not found or h.state is distinct from 'held' or h.checkout_create_started_at is null
    or h.checkout_id is null or h.payment_intent_id is null
    or not exists(select 1 from lw_offer_events.paid_offer_reconciliation r where r.order_id=h.id
       and r.checkout_id=h.checkout_id and r.payment_intent_id=h.payment_intent_id
       and r.result in ('seating','payment_review'))
    then raise exception using errcode='P7501',message='native_projection_needs_paid_evidence'; end if;
  select * into s from public.class_sessions where id=p_class for update;
  if not found or s.course_id::text is distinct from h.snapshot->>'course_id'
    or s.location_id::text is distinct from h.snapshot->>'location_id'
    or s.lead_instructor_id is distinct from h.instructor_id or s.resource_id is distinct from h.resource_id
    or s.start_at is distinct from (h.snapshot->>'starts_at')::timestamptz
    or s.end_at is distinct from (h.snapshot->>'ends_at')::timestamptz
    or s.consumption_start_at is distinct from lower(h.occupied)
    or s.consumption_end_at is distinct from upper(h.occupied)
    or (h.snapshot->>'class_session_id' is not null and s.id::text is distinct from h.snapshot->>'class_session_id')
    or s.registration_backend is distinct from 'landerware' or s.visibility is distinct from 'public'
    or s.registration_status is distinct from 'open' or coalesce(s.status,'') not in ('scheduled','active')
    or nullif(s.external_class_id,'') is null or s.external_class_id ~ '^[0-9]+$'
    then raise exception using errcode='P7501',message='native_projection_session_mismatch'; end if;
  select course_key,registration_profile_key into v_course_key,v_profile
    from public.courses where id=s.course_id;
  v_unit:=(h.snapshot->>'unit_cents')::integer;
  if v_course_key='aha-bls-provider' and v_profile='native_bls_209806_v1' then
    v_public_course:='209806';
  elsif v_course_key='aha-heartsaver-fa-cpr-aed' and v_profile='native_heartsaver_209809_draft'
        and s.course_id='23dfcfa7-4224-46ed-8d45-64d43d5425db'::uuid then
    -- Installed by the independent Heartsaver scope migration, deliberately
    -- disabled until verified. This is not a fallback to the corporate profile.
    if to_regclass('public.native_heartsaver_full_course_policy') is null
       or to_regprocedure('public.native_heartsaver_full_course_ready(text,timestamptz)') is null
       then raise exception using errcode='P7501',message='heartsaver_scope_not_installed'; end if;
    select p.max_students,p.unit_amount,q.instructor_id into v_scope_cap,v_scope_unit,v_scope_instructor
      from public.native_heartsaver_full_course_policy p
      join public.instructor_qualifications q on q.id=p.source_qualification_id
      join public.locations venue on venue.id=s.location_id and venue.location_key='910cpr-office-shipyard'
       and venue.scheduling_status='active'
      where p.public_course_id='209809' and p.course_id=s.course_id
        and p.profile_key=v_profile and p.scope_id='brian-shipyard-b.v1'
        and p.enabled and p.verified and p.publication_enabled
        and public.native_heartsaver_full_course_ready('209809',s.end_at)
        and s.end_at=s.start_at+make_interval(mins=>p.instruction_minutes)
        and s.consumption_end_at=s.end_at+make_interval(mins=>p.cleanup_minutes);
    if not found or s.max_students is null or s.max_students>v_scope_cap
       or v_scope_instructor is distinct from h.instructor_id or v_scope_unit is distinct from v_unit
       then raise exception using errcode='P7501',message='heartsaver_scope_not_verified'; end if;
    v_public_course:='209809';
  else raise exception using errcode='P7501',message='native_projection_course_not_supported';
  end if;
  select * into a from lw_offer_events.offer_checkout_intake where order_id=h.id;
  if not found or jsonb_array_length(a.students)<>h.quantity
    or (select count(distinct st->>'email') from jsonb_array_elements(a.students) st)<>h.quantity
    or v_unit is null
    then raise exception using errcode='P7501',message='native_projection_intake_mismatch'; end if;

  if pg_catalog.to_regclass('lw_offer_events.sandbox_manual_option_snapshot') is not null then
    select projection into v_option from lw_offer_events.sandbox_manual_option_snapshot where order_id=h.id;
  end if;
  if pg_catalog.to_regclass('lw_offer_events.sandbox_promo_priced_seats') is not null then
    select p.discounted_indexes,p.discount_per_seat,p.unit_cents,r.total,r.uses
      into v_promo_indexes,v_promo_cut,v_promo_unit,v_promo_total,v_promo_uses
      from lw_offer_events.sandbox_promo_priced_seats p
      join lw_offer_events.sandbox_promo_redemption r on r.order_id=p.order_id
      where p.order_id=h.id;
    v_promo_inserted:=found;
  end if;
  if v_promo_inserted then
    if v_option is not null or h.checkout_id !~ '^cs_test_[A-Za-z0-9]+$'
      or v_promo_unit is distinct from v_unit or v_promo_total is distinct from h.final_cents
      or v_promo_uses is distinct from cardinality(v_promo_indexes)
      or coalesce(v_promo_cut,0) not between 1 and v_unit
      or exists(select 1 from unnest(v_promo_indexes) as i(idx) where i.idx is null or i.idx<0 or i.idx>=h.quantity)
      or v_promo_uses<>(select count(distinct i.idx) from unnest(v_promo_indexes) as i(idx))
      or v_unit::bigint*h.quantity-v_promo_cut::bigint*v_promo_uses<>h.final_cents
    then raise exception using errcode='P7501',message='native_projection_promo_mismatch'; end if;
    v_discount:=v_promo_cut*v_promo_uses;
  elsif v_option is null then
    if v_unit::bigint*h.quantity<>h.final_cents
       then raise exception using errcode='P7501',message='native_projection_intake_mismatch'; end if;
  elsif h.checkout_id !~ '^cs_test_[A-Za-z0-9]+$'
    or v_option->'total' is distinct from to_jsonb(h.final_cents)
    or v_option->'profileSnapshot'->>'profileKey' is distinct from v_profile
    or exists(select 1 from jsonb_array_elements(a.students) with ordinality v(st,ix)
      where lower(v_option->'profileSnapshot'->'inputs'->((v.ix-1)::integer)->'fields'->>'email')
            is distinct from v.st->>'email')
  then raise exception using errcode='P7501',message='native_projection_option_mismatch'; end if;

  -- Check occupancy before adding this order to the native hold count. The
  -- installed finalizer adds back its own hold after clamping remaining to 0.
  -- This protects a class changed by an independent canonical admin writer.
  begin
    v_seats:=public.landerware_public_seat_state(s.id);
  exception when raise_exception then
    if sqlerrm in ('unverified_capacity','external_reconciliation_required','native_occupancy_conflict',
                   'native_authority_identity_changed','native_authority_disabled','session_not_open')
      then raise exception using errcode='P7501',message='native_projection_seat_authority_unverified';
    else raise; end if;
  end;
  if coalesce((v_seats->>'remaining')::integer,-1)<h.quantity
     then raise exception using errcode='P7501',message='native_projection_seats_unavailable'; end if;

  -- Existing native-v1 finalizer consumes this precise schema. Populate it
  -- once as part of the same transaction; conflicts are reviewed, never overwritten.
  begin
    insert into public.landerware_public_orders(
      id,idempotency_key,external_class_id,class_session_id,course_id,payer_email,payer_phone,status,currency,
      subtotal,discount,total,stripe_checkout_session_id,hold_expires_at,registration_profile_snapshot,checkout_runtime_version)
    values(h.id,'lw-offer-'||h.id,s.external_class_id,s.id,v_public_course,a.payer_email,a.payer_phone,'checkout_open',h.currency,
      h.final_cents+v_discount,v_discount,h.final_cents,h.checkout_id,h.expires_at,
      coalesce(v_option->'profileSnapshot',jsonb_build_object('profileKey',v_profile,'offerId',h.offer_id)),
      'native-v1');
    insert into public.landerware_public_order_students(
      order_id,first_name,last_name,email,phone,unit_amount,selected_addons,discount,selected_options)
    select h.id,v.st->>'firstName',v.st->>'lastName',v.st->>'email',v.st->>'phone',coalesce((v_option->'students'->((v.ix-1)::integer)->>'unit_amount')::integer,v_unit),
      coalesce(v_option->'students'->((v.ix-1)::integer)->'selected_addons','[]'::jsonb),
      case when (v.ix-1)::integer=any(v_promo_indexes) then v_promo_cut else 0 end,
      jsonb_build_object('clientIndex',v.ix-1)
    from jsonb_array_elements(a.students) with ordinality v(st,ix);
  exception when unique_violation then
    raise exception using errcode='P7501',message='native_projection_order_conflict';
  end;
end;
$$;
revoke all on function lw_offer_events.project_paid_native_order(uuid,uuid) from public,anon,authenticated;
grant execute on function lw_offer_events.project_paid_native_order(uuid,uuid) to service_role;

