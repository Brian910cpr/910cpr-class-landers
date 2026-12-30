-- Owner-only read model for NOW; does not change bookings or infer attendance.
create or replace function public.owner_now_timeline()
returns jsonb
language sql
stable
security invoker
set search_path to public, pg_temp
as $fn$
with clock as (select statement_timestamp() as checked_at),
classes as (
  select s.id,s.start_at,s.end_at,s.status,
         coalesce(c.name,'Course unknown') course_name,l.name location_name
  from public.class_sessions s
  left join public.courses c on c.id=s.course_id
  left join public.locations l on l.id=s.location_id
  where s.record_scope='operational'
    and s.status in ('scheduled','active','completed')
),
upcoming as (
  select s.*, count(r.id) participant_count
  from classes s cross join clock k
  left join public.registrations r on r.class_session_id=s.id
    and r.canceled_at is null and r.status in ('active','confirmed','registered','scheduled','completed')
  where s.status in ('scheduled','active') and s.end_at>k.checked_at
    and s.start_at<k.checked_at+interval '7 days'
  group by s.id,s.start_at,s.end_at,s.status,s.course_name,s.location_name
),
attendance as (
  select s.*,count(*) unresolved_count
  from classes s cross join clock k
  join public.registrations r on r.class_session_id=s.id
  where s.end_at<=k.checked_at
    and r.canceled_at is null and r.status in ('active','confirmed','registered','scheduled')
    and not exists(select 1 from public.participant_completions p where p.registration_id=r.id
      and p.completion_status in ('passed','completed','failed','no_show','did_not_attend','withdrawn','canceled','cancelled'))
    and nullif(btrim(r.historical_ecard_code),'') is null
    and not exists(select 1 from public.participant_credentials p where p.registration_id=r.id
      and p.status in ('issued','active','claimed','expired')
      and nullif(btrim(p.credential_number),'') is not null)
  group by s.id,s.start_at,s.end_at,s.status,s.course_name,s.location_name
)
select jsonb_build_object(
  'checked_at',(select checked_at from clock),
  'upcoming_total',(select count(*) from upcoming),
  'upcoming',coalesce((select jsonb_agg(u order by u.start_at,u.id) from upcoming u),'[]'::jsonb),
  'attendance_total',(select count(*) from attendance),
  'attendance',coalesce((select jsonb_agg(a order by a.end_at,a.id) from attendance a),'[]'::jsonb)
);
$fn$;
revoke all on function public.owner_now_timeline() from public,anon,authenticated;
grant execute on function public.owner_now_timeline() to service_role;
