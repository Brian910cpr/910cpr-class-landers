create or replace function public.cbpt_reserve_dec6(
  p_request uuid, p_name text, p_phone text, p_email text, p_count integer, p_ip_hash text
) returns jsonb
language plpgsql security invoker set search_path = pg_catalog, public
as $$
declare
  sid constant uuid := 'c3551746-0965-4777-8ac9-d8a65ecee582';
  e public.class_sessions%rowtype;
  receipt public.registrations%rowtype;
  cid uuid;
  used_seats bigint;
  email_key text;
  contact_name text := regexp_replace(trim(coalesce(p_name,'')), '\s+', ' ', 'g');
  contact_email text := lower(trim(coalesce(p_email,'')));
begin
  if p_request is null or length(contact_name) not between 2 and 120
    or contact_name ~ '[[:cntrl:]]' or length(contact_email)>254
    or contact_email !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'
    or p_phone is null or p_phone !~ '^[0-9]{10,15}$' or p_ip_hash is null or p_ip_hash !~ '^[a-f0-9]{64}$'
    or p_count is null or p_count<1 or p_count>20 then
    return jsonb_build_object('code','invalid');
  end if;
  select * into e from public.class_sessions where id=sid for update;
  if not found then return jsonb_build_object('code','closed'); end if;
  select * into receipt from public.registrations
  where class_session_id=sid and idempotency_key='cbpt-dec6:'||p_request::text limit 1;
  if found then
    if receipt.status<>'registered' or not (receipt.optional_survey @> jsonb_build_object('attendeeCount',p_count,'cbptName',contact_name,'cbptEmail',contact_email,'cbptPhone',p_phone)) then
      return jsonb_build_object('code','duplicate');
    end if;
    return jsonb_build_object('code','ok','emailKey','cbpt-dec6-confirm:'||receipt.id::text);
  end if;
  if e.status<>'scheduled' or e.registration_status<>'open' or e.registration_backend<>'landerware'
    or e.start_at<=now() or e.max_students is null or e.max_students<1
    or e.start_at<>timestamptz '2026-12-06 13:00:00-05' then
    return jsonb_build_object('code','closed');
  end if;
  if (select count(*) from public.registrations where class_session_id=sid and registration_source='cbpt_web'
    and created_at>now()-interval '1 hour' and optional_survey->>'cbptIp' = p_ip_hash)>=5 then
    return jsonb_build_object('code','rate');
  end if;
  if exists (select 1 from public.registrations r join public.customers c on c.id=r.customer_id
    where r.class_session_id=sid and (lower(trim(c.email))=contact_email or
      (regexp_replace(coalesce(c.phone,''),'[^0-9]','','g') in (p_phone,'1'||p_phone) and
      lower(trim(c.first_name||' '||c.last_name))=lower(contact_name)))) then
    return jsonb_build_object('code','duplicate');
  end if;
  select coalesce(sum(case when coalesce(optional_survey->>'attendeeCount','') ~ '^[1-9][0-9]{0,2}$'
      then (optional_survey->>'attendeeCount')::integer else 1 end),0) into used_seats
  from public.registrations where class_session_id=sid and status not in ('cancelled','canceled','removed','void','refunded','rejected');
  if used_seats+p_count>least(e.max_students,20) then return jsonb_build_object('code','full'); end if;
  select id into cid from public.customers
    where lower(trim(email))=contact_email and lower(trim(first_name||' '||last_name))=lower(contact_name)
    order by created_at,id limit 1;
  if cid is null then
    insert into public.customers(first_name,last_name,email,phone)
      values(split_part(contact_name,' ',1), trim(substr(contact_name,length(split_part(contact_name,' ',1))+1)),contact_email,p_phone)
      returning id into cid;
  end if;
  insert into public.registrations(customer_id,class_session_id,status,registration_source,idempotency_key,optional_survey)
    values(cid,sid,'registered','cbpt_web','cbpt-dec6:'||p_request::text,
      jsonb_build_object('attendeeCount',p_count,'cbptName',contact_name,'cbptEmail',contact_email,'cbptPhone',p_phone,'cbptIp',p_ip_hash))
    returning * into receipt;
  email_key := 'cbpt-dec6-confirm:'||receipt.id::text;
  insert into public.transactional_email_outbox(idempotency_key,class_session_id,notification_type,recipient_email,payload)
    values(email_key,sid,'submitter_confirmation',contact_email,
        jsonb_build_object('kind','cbpt_dec6','attendeeCount',p_count,'subject','Confirmed: Dec. 6 Family & Friends CPR at CBPT',
          'text','Your group of '||p_count||' is registered for free Family & Friends CPR on Sunday, December 6, 2026, from 1 to 3 p.m. at Carolina Beach Physical Therapy, 1300 Bridge Barrier Road, Building 3, Carolina Beach, NC 28428. Reply to brian@910cpr.com or call 910-395-5193 if your plans change.'));
  return jsonb_build_object('code','ok','emailKey',email_key);
end;
$$;
revoke all on function public.cbpt_reserve_dec6(uuid,text,text,text,integer,text) from public, anon, authenticated;
grant execute on function public.cbpt_reserve_dec6(uuid,text,text,text,integer,text) to service_role;
