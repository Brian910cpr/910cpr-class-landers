-- Staging only. Installed native-v1 is not yet attached to this pilot.
-- Intake lives alongside the hold; it is never published or sent in Stripe metadata.
create table lw_offer_events.offer_checkout_intake (
  order_id uuid primary key references lw_offer_events.offer_hold(id),
  payer_email text not null,
  payer_phone text,
  students jsonb not null check (jsonb_typeof(students)='array'),
  recorded_at timestamptz not null default now()
);
revoke all on lw_offer_events.offer_checkout_intake from public, anon, authenticated;
grant select, insert on lw_offer_events.offer_checkout_intake to service_role;

-- One transaction validates buyer data, claims the trusted calendar quote and
-- snapshots the exact student list. No pre-payment class/roster writes.
create function lw_offer_events.claim_offer_checkout_intake(
  p_intent uuid,p_offer_id text,p_seen_unit_cents integer,p_payer_email text,p_payer_phone text,p_students jsonb
) returns uuid language plpgsql security invoker set search_path='' as $$
declare
  v_email text:=lower(btrim(p_payer_email));
  v_phone text:=nullif(btrim(p_payer_phone),'');
  v_student jsonb;
  v_students jsonb:='[]';
  v_first text;
  v_last text;
  v_student_email text;
  v_student_phone text;
  v_hold lw_offer_events.offer_hold;
  v_saved lw_offer_events.offer_checkout_intake;
begin
  if v_email is null or length(v_email)>254
     or v_email !~ '^[^[:space:]@]+@[^[:space:]@.]+(\.[^[:space:]@.]+)+$'
     or (v_phone is not null and v_phone !~ '^[+0-9(). -]{7,32}$')
     or jsonb_typeof(p_students) is distinct from 'array'
     then raise exception 'invalid_checkout_intake'; end if;
  if jsonb_array_length(p_students) not between 1 and 10
     then raise exception 'invalid_checkout_intake'; end if;
  for v_student in select value from jsonb_array_elements(p_students) loop
    if jsonb_typeof(v_student) is distinct from 'object'
      then raise exception 'invalid_checkout_student'; end if;
    if v_student - array['firstName','lastName','email','phone'] <> '{}'::jsonb
      or jsonb_typeof(v_student->'firstName') is distinct from 'string'
      or jsonb_typeof(v_student->'lastName') is distinct from 'string'
      or jsonb_typeof(v_student->'email') is distinct from 'string'
      or jsonb_typeof(v_student->'phone') is distinct from 'string'
      then raise exception 'invalid_checkout_student'; end if;
    v_first:=btrim(v_student->>'firstName');
    v_last:=btrim(v_student->>'lastName');
    v_student_email:=lower(btrim(v_student->>'email'));
    v_student_phone:=btrim(v_student->>'phone');
    if length(v_first) not between 1 and 100 or length(v_last) not between 1 and 100
      or v_first ~ '[[:cntrl:]]' or v_last ~ '[[:cntrl:]]'
      or length(v_student_email)>254
      or v_student_email !~ '^[^[:space:]@]+@[^[:space:]@.]+(\.[^[:space:]@.]+)+$'
      or v_student_phone !~ '^[+0-9(). -]{7,32}$'
      or length(regexp_replace(v_student_phone,'[^0-9]','','g')) not between 7 and 15
      then raise exception 'invalid_checkout_student'; end if;
    if exists(select 1 from jsonb_array_elements(v_students) v where v->>'email'=v_student_email)
       then raise exception 'duplicate_checkout_student'; end if;
    v_students:=v_students||jsonb_build_array(jsonb_build_object(
      'firstName',v_first,'lastName',v_last,'email',v_student_email,'phone',v_student_phone));
  end loop;
  v_hold:=lw_offer_events.claim_calendar_offer(p_intent,p_offer_id,jsonb_array_length(v_students),p_seen_unit_cents);
  select * into v_saved from lw_offer_events.offer_checkout_intake where order_id=v_hold.id;
  if found then
    if v_saved.payer_email is distinct from v_email or v_saved.payer_phone is distinct from v_phone
       or v_saved.students is distinct from v_students then raise exception 'offer_intent_conflict'; end if;
  else
    -- Don't retrofit student/payer data onto an order already sent to Stripe.
    if v_hold.state <> 'held' or v_hold.checkout_create_started_at is not null
       then raise exception 'invalid_checkout_intake_state'; end if;
    insert into lw_offer_events.offer_checkout_intake(order_id,payer_email,payer_phone,students)
      values(v_hold.id,v_email,v_phone,v_students);
  end if;
  return v_hold.id;
end;
$$;
revoke all on function lw_offer_events.claim_offer_checkout_intake(uuid,text,integer,text,text,jsonb)
  from public, anon, authenticated;
grant execute on function lw_offer_events.claim_offer_checkout_intake(uuid,text,integer,text,text,jsonb)
  to service_role;
