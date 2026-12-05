-- Staging only. A trusted LanderWare publisher must write and invalidate
-- this exact promotion grant alongside the public offer and its blockers.
-- A paid callback is never free to construct a class from customer input.
create table lw_offer_events.promotion_grant (
  offer_id text primary key,
  course_id uuid not null,
  location_id uuid not null,
  instructor_id uuid not null,
  resource_id uuid not null,
  starts_at timestamptz not null,
  ends_at timestamptz not null,
  occupied tstzrange not null,
  capacity integer not null check(capacity between 1 and 100),
  revoked_at timestamptz
);
revoke all on lw_offer_events.promotion_grant from public,anon,authenticated;
grant select,insert,update on lw_offer_events.promotion_grant to service_role;

-- Override the stand-in used by the paid-seating fixture. Existing anchors
-- use their canonical id; unseated offers use one durable source_offer_id.
create function lw_offer_events.prepare_offer_native_order(h lw_offer_events.offer_hold)
returns uuid language plpgsql security invoker set search_path='' as $$
declare
  g lw_offer_events.promotion_grant;
  c public.courses;
  s public.class_sessions;
  venue public.locations;
  teacher public.people;
  room public.resources;
  v_id uuid;
begin
  perform 1 from lw_offer_events.publication where singleton for update;
  select * into h from lw_offer_events.offer_hold where id=h.id for update;
  if not found or h.state is distinct from 'held' or h.checkout_id is null or h.payment_intent_id is null
    or not exists(select 1 from lw_offer_events.paid_offer_reconciliation x where x.order_id=h.id
      and x.checkout_id=h.checkout_id and x.payment_intent_id=h.payment_intent_id and x.result in ('seating','payment_review'))
    then raise exception using errcode='P7501',message='canonical_promotion_requires_paid_evidence'; end if;
  select * into g from lw_offer_events.promotion_grant where offer_id=h.offer_id for update;
  if not found or g.revoked_at is not null or g.starts_at<=clock_timestamp()
    or g.course_id::text is distinct from h.snapshot->>'course_id'
    or g.location_id::text is distinct from h.snapshot->>'location_id'
    or g.instructor_id is distinct from h.instructor_id or g.resource_id is distinct from h.resource_id
    or g.starts_at is distinct from (h.snapshot->>'starts_at')::timestamptz
    or g.ends_at is distinct from (h.snapshot->>'ends_at')::timestamptz or g.occupied is distinct from h.occupied
    or h.quantity>g.capacity
    then raise exception using errcode='P7501',message='canonical_promotion_grant_not_current'; end if;

  -- Match current native materialization's table lock so a simultaneous
  -- admin/native class insert cannot slip between conflict check and insert.
  -- Canonical mutations take their table lock before fencing their revision.
  -- We already own the fence: never wait for their table lock in reverse order.
  begin
    lock table public.class_sessions,public.landerware_sessions in share row exclusive mode nowait;
  exception when lock_not_available then
    raise exception using errcode='P7501',message='canonical_promotion_concurrent_schedule_write';
  end;
  select * into c from public.courses where id=g.course_id for share;
  select * into venue from public.locations where id=g.location_id
    and scheduling_status='active' and public for share;
  select * into teacher from public.people where id=g.instructor_id and active for share;
  select * into room from public.resources where id=g.resource_id and active and location_id=g.location_id for share;
  if c.id is null or venue.id is null or teacher.id is null or room.id is null
    or coalesce(room.capacity,0)<g.capacity then
    raise exception using errcode='P7501',message='canonical_promotion_room_instructor_or_course_unverified';
  end if;

  v_id:=nullif(h.snapshot->>'class_session_id','')::uuid;
  if v_id is null then
    if (select count(*) from public.class_sessions where source_offer_id=h.offer_id)>1
      then raise exception using errcode='P7501',message='canonical_promotion_duplicate_anchor'; end if;
    select id into v_id from public.class_sessions where source_offer_id=h.offer_id;
  elsif not exists(select 1 from public.class_sessions where id=v_id) then
    raise exception using errcode='P7501',message='canonical_promotion_bound_anchor_missing';
  end if;
  if exists(select 1 from public.class_sessions other
     where other.record_scope='operational' and other.status in ('scheduled','active','confirmed')
      and other.id is distinct from v_id
      and (other.lead_instructor_id=g.instructor_id or other.resource_id=g.resource_id
        or (other.resource_id is null and other.location_id=g.location_id))
      and tstzrange(coalesce(other.consumption_start_at,other.start_at),
        coalesce(other.consumption_end_at,other.end_at),'[)') && g.occupied)
    then raise exception using errcode='P7501',message='canonical_promotion_occupancy_changed'; end if;
  if v_id is null then
    insert into public.class_sessions(source,status,record_scope,course_id,start_at,end_at,timezone,
      consumption_start_at,consumption_end_at,lead_instructor_id,location_id,resource_id,max_students,
      registration_backend,visibility,registration_status,external_class_id,source_offer_id,price,
      advertised_duration_minutes,external_session_evidence)
    values('landerware_event','scheduled','operational',c.id,g.starts_at,g.ends_at,'America/New_York',
      lower(g.occupied),upper(g.occupied),teacher.id,venue.id,room.id,g.capacity,
      'landerware','public','open',h.offer_id,h.offer_id,(h.snapshot->>'unit_cents')::numeric/100,
      (extract(epoch from g.ends_at-g.starts_at)/60)::integer,
      jsonb_build_object('kind','landerware_paid_calendar_offer','offer_id',h.offer_id))
    returning id into v_id;
  end if;
  select * into s from public.class_sessions where id=v_id for update;
  if s.id is null or s.max_students is null or s.max_students>g.capacity
    or s.course_id is distinct from g.course_id or s.location_id is distinct from g.location_id
    or s.lead_instructor_id is distinct from g.instructor_id or s.resource_id is distinct from g.resource_id
    or s.start_at is distinct from g.starts_at or s.end_at is distinct from g.ends_at
    or s.consumption_start_at is distinct from lower(g.occupied) or s.consumption_end_at is distinct from upper(g.occupied)
    or nullif(s.external_class_id,'') is null then
    raise exception using errcode='P7501',message='canonical_promotion_anchor_changed';
  end if;
  if exists(select 1 from public.landerware_sessions w where (w.class_session_id=s.id or w.external_session_id=s.external_class_id)
     and (w.class_session_id is distinct from s.id or w.external_session_id is distinct from s.external_class_id
       or w.course_id is distinct from c.course_key or w.starts_at is distinct from s.start_at
       or w.ends_at is distinct from s.end_at or (w.instructor_id is not null and w.instructor_id is distinct from teacher.id)))
    then raise exception using errcode='P7501',message='canonical_promotion_workspace_changed'; end if;
  if not exists(select 1 from public.landerware_sessions where class_session_id=s.id) then
    insert into public.landerware_sessions(external_session_id,class_session_id,course_id,course_name,starts_at,ends_at,
      location_name,instructor_id,instructor_name,provenance,requirements_manifest)
    values(s.external_class_id,s.id,c.course_key,c.name,s.start_at,s.end_at,venue.name,teacher.id,teacher.display_name,
      'landerware_paid_calendar_offer:'||h.offer_id,'{}');
  end if;
  if (select count(*) from public.landerware_sessions where class_session_id=s.id)<>1 then
    raise exception using errcode='P7501',message='canonical_promotion_duplicate_workspace';
  end if;
  perform lw_offer_events.project_paid_native_order(h.id,s.id);
  return s.id;
end;
$$;
revoke all on function lw_offer_events.prepare_offer_native_order(lw_offer_events.offer_hold) from public,anon,authenticated;
grant execute on function lw_offer_events.prepare_offer_native_order(lw_offer_events.offer_hold) to service_role;

