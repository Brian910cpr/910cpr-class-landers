-- Staging only: one public Heartsaver retail pilot from a trusted LanderWare
-- producer, never from a browser or the legacy preview feed. The source worker
-- passes the revision it actually evaluated against current blockers.
-- Separate reviewed physical-room binding, intentionally empty on install.
-- The publication service may read the binding but cannot assign or change it.
create table lw_offer_events.heartsaver_pilot_room_binding (
  scope_id text primary key check (scope_id='brian-shipyard-b.v1'),
  location_id uuid not null references public.locations(id),
  resource_id uuid not null references public.resources(id),
  review_reference text not null check (nullif(btrim(review_reference),'') is not null),
  reviewed_at timestamptz not null
);
revoke all on lw_offer_events.heartsaver_pilot_room_binding from public,anon,authenticated,service_role;
grant select on lw_offer_events.heartsaver_pilot_room_binding to service_role;

create function lw_offer_events.publish_heartsaver_pilot(
   p_revision bigint,p_observed_at timestamptz,p_valid_until timestamptz,
   p_start timestamptz,p_location uuid,p_instructor uuid,p_resource uuid
) returns text language plpgsql security invoker set search_path='' as $$
declare
   pub lw_offer_events.publication;
   cid constant uuid:='23dfcfa7-4224-46ed-8d45-64d43d5425db';
   v_now timestamptz;
   v_end timestamptz;
   v_cleanup_end timestamptz;
   v_id text;
   v_url text;
   v_capacity integer;
   v_room_cap integer;
   v_price integer;
   v_instructor uuid;
   v_held integer;
   v_date text;
   v_time text;
   v_ics text;
   v_csv text;
begin
   select * into strict pub from lw_offer_events.publication where singleton for update;
   -- The snapshot can expire while queued behind a source change or hold.
   v_now:=clock_timestamp();
   if p_revision is distinct from pub.source_revision or
     p_start is null or p_start<=v_now or p_observed_at is null or p_observed_at>v_now
     or p_valid_until is null or p_valid_until<=v_now or p_valid_until>p_observed_at+interval '15 minutes'
     or (pub.published_revision=p_revision and pub.observed_at>=p_observed_at)
   then return null; end if;
   -- Refuse a mixed-course ledger. This disposable pilot is not the shared
   -- multi-family publication writer and may not overwrite its bundle.
   if exists(select 1 from lw_offer_events.bookable_offer b
     where b.course_id<>cid and b.source_revision=pub.source_revision
       and b.valid_until>v_now) then return null; end if;
   if to_regclass('public.native_heartsaver_full_course_policy') is null
      or to_regprocedure('public.native_heartsaver_full_course_ready(text,timestamptz)') is null then return null; end if;
   select p_start+make_interval(mins=>p.instruction_minutes),
     p_start+make_interval(mins=>p.instruction_minutes+p.cleanup_minutes),
     p.max_students,p.unit_amount,q.instructor_id,room.capacity
     into v_end,v_cleanup_end,v_capacity,v_price,v_instructor,v_room_cap
     from public.native_heartsaver_full_course_policy p
     join public.instructor_qualifications q on q.id=p.source_qualification_id
     join public.locations loc on loc.id=p_location and loc.public and loc.scheduling_status='active'
       and loc.location_key='910cpr-office-shipyard'
     join lw_offer_events.heartsaver_pilot_room_binding binding on binding.scope_id=p.scope_id
       and binding.location_id=p_location and binding.resource_id=p_resource
       and binding.reviewed_at<=v_now
     join public.resources room on room.id=binding.resource_id and room.location_id=loc.id and room.active
     where p.course_id=cid and p.public_course_id='209809' and p.scope_id='brian-shipyard-b.v1'
       and p.enabled and p.verified and p.publication_enabled
       and public.native_heartsaver_full_course_ready('209809',p_start+make_interval(mins=>p.instruction_minutes));
   if not found or v_instructor is distinct from p_instructor or v_capacity is null
      or v_room_cap is null or v_room_cap<v_capacity or v_price is distinct from 9500 then return null; end if;
   v_id:='lw-offer-v2-'||encode(sha256(convert_to(jsonb_build_array(
      '910CPR',cid,p_location,p_resource,extract(epoch from p_start))::text,'UTF8')),'hex');
   -- Do not fork an existing anchor or overwrite an earlier held promise.
   if exists(select 1 from lw_offer_events.promotion_grant g where g.offer_id=v_id and (
       g.revoked_at is not null or g.instructor_id is distinct from p_instructor
       or g.capacity is distinct from v_capacity or g.ends_at is distinct from v_end
       or g.occupied is distinct from tstzrange(p_start,v_cleanup_end,'[)'))) then return null; end if;
   if exists(select 1 from public.class_sessions s where s.record_scope='operational'
       and s.status in ('active','scheduled','confirmed') and
       (s.lead_instructor_id=p_instructor or s.resource_id=p_resource or (s.resource_id is null and s.location_id=p_location))
       and tstzrange(coalesce(s.consumption_start_at,s.start_at),
        coalesce(s.consumption_end_at,s.end_at),'[)') && tstzrange(p_start,v_cleanup_end,'[)')) then return null; end if;
   if exists(select 1 from lw_offer_events.offer_hold h where h.state='held' and h.offer_id<>v_id
       and (h.instructor_id=p_instructor or h.resource_id=p_resource)
       and h.occupied && tstzrange(p_start,v_cleanup_end,'[)')) then return null; end if;
   select coalesce(sum(quantity),0)::integer into v_held from lw_offer_events.offer_hold where offer_id=v_id and state='held';
   if v_held>=v_capacity then return null; end if;
   v_url:='https://www.910cpr.com/register/?session='||v_id;
   v_date:=to_char(p_start at time zone 'America/New_York','YYYY-MM-DD');
   v_time:=to_char(p_start at time zone 'America/New_York','HH24:MI');
   -- Keep field contents deterministic and non-sensitive.
   v_csv:='course,location,date,time,seats_left,registration_url'||E'\n'||
     'AHA Heartsaver First Aid CPR AED,Shipyard Room B,'||v_date||','||v_time||','||(v_capacity-v_held)||','||v_url||E'\n';
   v_ics:='BEGIN:VCALENDAR'||E'\r\nVERSION:2.0\r\nPRODID:-//910CPR//LanderWare//EN\r\nBEGIN:VEVENT\r\nUID:'||
      substring(v_id from 13)||'@910cpr.com'||E'\r\nDTSTAMP:'||to_char(p_observed_at at time zone 'UTC','YYYYMMDD"T"HH24MISS"Z"')||
      E'\r\nDTSTART:'||to_char(p_start at time zone 'UTC','YYYYMMDD"T"HH24MISS"Z"')||
      E'\r\nDTEND:'||to_char(v_end at time zone 'UTC','YYYYMMDD"T"HH24MISS"Z"')||
      E'\r\nSUMMARY:AHA Heartsaver First Aid CPR AED\r\nLOCATION:Shipyard Room B\r\nURL:'||
      substring(v_url from 1 for 71)||E'\r\n '||substring(v_url from 72)||E'\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n';
   if not lw_offer_events.commit_publication(p_revision,p_observed_at,p_valid_until,
     jsonb_build_object('offers',jsonb_build_array(jsonb_build_object(
       'offerId',v_id,'course','AHA Heartsaver First Aid CPR AED','courseId','209809','location','Shipyard Room B',
       'startsAt',p_start,'endsAt',v_end,'date',v_date,'time',v_time,'seatCount',v_capacity-v_held,'amountCents',v_price,'registrationUrl',v_url))),
     v_ics,v_csv) then return null; end if;
   insert into lw_offer_events.promotion_grant (offer_id,course_id,location_id,instructor_id,resource_id,starts_at,ends_at,occupied,capacity)
     values(v_id,cid,p_location,p_instructor,p_resource,p_start,v_end,tstzrange(p_start,v_cleanup_end,'[)'),v_capacity)
     on conflict(offer_id) do nothing;
   insert into lw_offer_events.bookable_offer (offer_id,source_revision,course_id,location_id,instructor_id,resource_id,choice_scope,
     starts_at,ends_at,occupied_from,occupied_until,valid_until,remaining_seats,unit_cents,currency)
     values(v_id,p_revision,cid,p_location,p_instructor,p_resource,'heartsaver:shipyard:'||v_date,p_start,v_end,
       p_start,v_cleanup_end,p_valid_until,v_capacity,v_price,'usd')
     on conflict(offer_id) do update set source_revision=excluded.source_revision,valid_until=excluded.valid_until,
       remaining_seats=excluded.remaining_seats,unit_cents=excluded.unit_cents;
   -- This adapter is a single-offer pilot. Older checkout offers are not carried
   -- into a new bundle. Previously accepted holds retain their promotion grants.
   delete from lw_offer_events.bookable_offer where course_id=cid and offer_id<>v_id;
   return v_id;
end;
$$;
revoke all on function lw_offer_events.publish_heartsaver_pilot(bigint,timestamptz,timestamptz,timestamptz,uuid,uuid,uuid)
  from public,anon,authenticated;
grant execute on function lw_offer_events.publish_heartsaver_pilot(bigint,timestamptz,timestamptz,timestamptz,uuid,uuid,uuid)
  to service_role;

-- The authoritative calendar writer calls this in the same transaction as a
-- blocking change. Do not invoke it for mere expiry of the public bundle.
create function lw_offer_events.withdraw_heartsaver_pilot(p_offer_id text)
returns boolean language plpgsql security invoker set search_path='' as $$
begin
  perform 1 from lw_offer_events.publication where singleton for update;
  update lw_offer_events.promotion_grant set revoked_at=clock_timestamp()
   where offer_id=p_offer_id and revoked_at is null
     and course_id='23dfcfa7-4224-46ed-8d45-64d43d5425db'::uuid;
  if not found then return false; end if;
  update lw_offer_events.publication set canonical_revision=source_revision+1, source_revision=source_revision+1 where singleton;
  return true;
end;
$$;
revoke all on function lw_offer_events.withdraw_heartsaver_pilot(text) from public,anon,authenticated;
grant execute on function lw_offer_events.withdraw_heartsaver_pilot(text) to service_role;

-- Staging operator entry point, not an automatic trigger on resource writes.
-- The publication row is always locked before the resource row, in the same
-- order as the paid writer. Existing paid evidence and holds are not erased.
-- Exposing this operation requires a similarly scoped authorized room editor.
create function lw_offer_events.pause_heartsaver_pilot_room(p_resource uuid)
returns boolean language plpgsql security invoker set search_path='' as $$
begin
  perform 1 from lw_offer_events.publication where singleton for update;
  update public.resources room set active=false
  from lw_offer_events.heartsaver_pilot_room_binding binding
  where binding.scope_id='brian-shipyard-b.v1' and binding.resource_id=p_resource
    and room.id=binding.resource_id and room.location_id=binding.location_id and room.active;
  if not found then return false; end if;
  update lw_offer_events.publication set canonical_revision=source_revision+1, source_revision=source_revision+1 where singleton;
  return true;
end;
$$;
-- No authenticated or publication worker grants: only a separately approved
-- room operator (or the disposable fixture owner) may get this capability.
revoke all on function lw_offer_events.pause_heartsaver_pilot_room(uuid) from public,anon,authenticated,service_role;

-- The exact reviewed resource is frozen on a server-owned hold. This read
-- runs under the already-held publication lock before any checkout begins.
create function lw_offer_events.heartsaver_pilot_room_accepts_checkout(p_resource uuid)
returns boolean language sql stable security invoker set search_path='' as $$
  select exists(select 1 from public.resources r where r.id=p_resource and r.active);
$$;
revoke all on function lw_offer_events.heartsaver_pilot_room_accepts_checkout(uuid) from public,anon,authenticated;
grant execute on function lw_offer_events.heartsaver_pilot_room_accepts_checkout(uuid) to service_role;

-- List exact unresolved Sandbox sessions already handed to the provider for
-- this paused room. Discovery only: neither provider nor roster is modified.
create function lw_offer_events.list_paused_room_sandbox_sessions(p_resource uuid,p_limit integer)
returns table(order_id uuid,checkout_id text)
language plpgsql stable security invoker set search_path='' as $$
begin
  if p_limit is null or p_limit not between 1 and 20 then raise exception 'invalid_paused_room_limit'; end if;
  return query
  select h.id,h.checkout_id from lw_offer_events.offer_hold h
  join lw_offer_events.heartsaver_pilot_room_binding b on b.resource_id=h.resource_id
  join public.resources r on r.id=b.resource_id and r.location_id=b.location_id
  where h.resource_id=p_resource and b.scope_id='brian-shipyard-b.v1' and not r.active
    and h.snapshot->>'course_id'='23dfcfa7-4224-46ed-8d45-64d43d5425db'
    and h.state='held' and h.checkout_create_started_at is not null and h.payment_intent_id is null
    and h.checkout_id ~ '^cs_test_[A-Za-z0-9]{1,250}$'
  order by h.checkout_create_started_at,h.id limit p_limit;
end;
$$;
revoke all on function lw_offer_events.list_paused_room_sandbox_sessions(uuid,integer) from public,anon,authenticated;
grant execute on function lw_offer_events.list_paused_room_sandbox_sessions(uuid,integer) to service_role;
