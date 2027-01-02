-- A request-only invitation must not revoke an outstanding direct-transfer invitation.
create function public.issue_registration_move_interest_link(p_registration_id uuid,p_token_sha256 text,p_expires_at timestamptz,p_reason text,p_deadline_at timestamptz default null)
returns jsonb language plpgsql security invoker set search_path='' as $$
declare r public.registrations; c public.customers; link_id uuid;
begin
 select * into r from public.registrations where id=p_registration_id for update;
 if r.id is null or r.status not in ('active','registered','confirmed') or exists(select 1 from public.participant_completions where registration_id=r.id) then raise exception 'registration_not_reschedulable'; end if;
 select * into c from public.customers where id=r.customer_id;
 if nullif(trim(c.email),'') is null then raise exception 'registration_email_missing'; end if;
 if p_expires_at is null or p_expires_at<=now() or p_expires_at>now()+interval '90 days' or nullif(trim(p_reason),'') is null then raise exception 'invalid_link_policy'; end if;
 insert into public.registration_reschedule_links(registration_id,token_sha256,expires_at,reason,deadline_at)
 values(r.id,p_token_sha256,p_expires_at,p_reason,p_deadline_at) returning id into link_id;
 return jsonb_build_object('linkId',link_id,'expiresAt',p_expires_at);
end $$;
revoke all on function public.issue_registration_move_interest_link(uuid,text,timestamptz,text,timestamptz) from public,anon,authenticated;
grant execute on function public.issue_registration_move_interest_link(uuid,text,timestamptz,text,timestamptz) to service_role;

-- Private handling state for move interest, separate from email and transfers.
create table public.registration_move_interest_receipts (
  message_id uuid primary key references public.landerware_messages(id),
  claim_id uuid,
  lease_until timestamptz,
  acknowledged_at timestamptz,
  attempts integer not null default 0
);
alter table public.registration_move_interest_receipts enable row level security;
revoke all on public.registration_move_interest_receipts from public, anon, authenticated;
grant select, insert, update on public.registration_move_interest_receipts to service_role;

create function public.registration_move_interest_pending()
returns jsonb language sql stable security invoker set search_path='' as $$
  select coalesce(jsonb_agg(to_jsonb(q) order by q.created_at,q.id),'[]'::jsonb)
  from (
    select m.id,m.operational_registration_id,m.body_text,m.created_at
    from public.landerware_messages m
    left join public.registration_move_interest_receipts r on r.message_id=m.id
    where m.template_key='registration-move-interest-v1' and m.delivery_status='pending'
      and r.acknowledged_at is null and (r.lease_until is null or r.lease_until<=now())
    order by m.created_at,m.id limit 100
  ) q;
$$;

create function public.claim_registration_move_interest()
returns jsonb language plpgsql security invoker set search_path='' as $$
declare selected uuid; claimed public.registration_move_interest_receipts; item public.landerware_messages;
begin
  -- Lock the immutable message first. Competing workers skip it rather than wait.
  select m.id into selected from public.landerware_messages m
  left join public.registration_move_interest_receipts r on r.message_id=m.id
  where m.template_key='registration-move-interest-v1' and m.delivery_status='pending'
    and r.acknowledged_at is null and (r.lease_until is null or r.lease_until<=now())
  order by m.created_at,m.id limit 1 for update of m skip locked;
  if selected is null then return jsonb_build_object('request',null); end if;
  insert into public.registration_move_interest_receipts as r (message_id,claim_id,lease_until,attempts)
  values(selected,gen_random_uuid(),now()+interval '10 minutes',1)
  on conflict(message_id) do update set claim_id=excluded.claim_id,lease_until=excluded.lease_until,attempts=r.attempts+1
  where r.acknowledged_at is null and (r.lease_until is null or r.lease_until<=now())
  returning * into claimed;
  if claimed.message_id is null then return jsonb_build_object('request',null); end if;
  select * into item from public.landerware_messages where id=claimed.message_id;
  return jsonb_build_object('request',jsonb_build_object(
    'id',item.id,'registrationId',item.operational_registration_id,'selection',item.body_text::jsonb,
    'createdAt',item.created_at,'claimId',claimed.claim_id,'leaseUntil',claimed.lease_until,'attempts',claimed.attempts));
end $$;

create function public.ack_registration_move_interest(p_message_id uuid,p_claim_id uuid)
returns jsonb language plpgsql security invoker set search_path='' as $$
declare r public.registration_move_interest_receipts;
begin
  select * into r from public.registration_move_interest_receipts where message_id=p_message_id for update;
  if r.message_id is null or p_claim_id is null or r.claim_id is distinct from p_claim_id then
    raise exception 'move_request_claim_unavailable';
  end if;
  if r.acknowledged_at is null then
    if r.lease_until is null or r.lease_until<=now() then raise exception 'move_request_claim_unavailable'; end if;
    update public.registration_move_interest_receipts set acknowledged_at=now()
    where message_id=r.message_id returning * into r;
  end if;
  return jsonb_build_object('acknowledged',true,'requestId',r.message_id,'acknowledgedAt',r.acknowledged_at);
end $$;

revoke all on function public.registration_move_interest_pending(),public.claim_registration_move_interest(),public.ack_registration_move_interest(uuid,uuid) from public,anon,authenticated;
grant execute on function public.registration_move_interest_pending(),public.claim_registration_move_interest(),public.ack_registration_move_interest(uuid,uuid) to service_role;
