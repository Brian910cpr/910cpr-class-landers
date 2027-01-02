-- Synthetic fixture only. No production data, transfer, or email.
begin;
\ir helpers/reschedule-synthetic.sql
do $$
declare source jsonb; invitation jsonb; original uuid; registration uuid;
begin
 if has_function_privilege('anon','public.issue_registration_move_interest_link(uuid,text,timestamptz,text,timestamptz)','execute')
   or has_function_privilege('authenticated','public.issue_registration_move_interest_link(uuid,text,timestamptz,text,timestamptz)','execute') then
  raise exception 'request link issuance not private';
 end if;
 source:=reschedule_test_fixture.registration('preserve-existing-invitation','359474',25);
 registration:=(source->>'registration')::uuid;
 select id into original from public.registration_reschedule_links where token_sha256=source->>'token';
 if original is null then raise exception 'missing existing invitation fixture'; end if;
 invitation:=public.issue_registration_move_interest_link(registration,repeat('a',64),now()+interval '1 day','Synthetic request');
 if (invitation->>'linkId')::uuid=original or not exists(select 1 from public.registration_reschedule_links where id=original and revoked_at is null and used_at is null)
  then raise exception 'issuing request invalidated existing transfer invitation'; end if;
 if (select count(*) from public.registration_reschedule_links where registration_id=registration and revoked_at is null)<>2
  then raise exception 'expected both invite modes to coexist'; end if;
end $$;
insert into public.landerware_messages(id,operational_registration_id,template_key,subject,body_text,idempotency_key,created_at)
values
 ('12000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','registration-move-interest-v1','Move','{"originalSessionId":"original","targetSessionId":"target"}','synthetic-one',now()-interval '10 minutes'),
 ('12000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000002','registration-move-interest-v1','Move','{"targetSessionId":"second"}','synthetic-two',now()-interval '1 minute'),
 ('12000000-0000-4000-8000-000000000003',null,'registration-rescheduled-v1','Confirmation','Synthetic','synthetic-mail',now()-interval '1 hour');
do $$
declare a jsonb; b jsonb; again jsonb; receipt jsonb; msg uuid; lease uuid; denied boolean;
begin
 if has_function_privilege('anon','public.claim_registration_move_interest()','execute')
   or has_function_privilege('authenticated','public.ack_registration_move_interest(uuid,uuid)','execute')
   or has_function_privilege('anon','public.registration_move_interest_pending()','execute') then
  raise exception 'queue grants not private';
 end if;
 if jsonb_array_length(public.registration_move_interest_pending())<>2 then raise exception 'wrong pending set'; end if;
 a:=public.claim_registration_move_interest()->'request';
 msg:=(a->>'id')::uuid; lease:=(a->>'claimId')::uuid;
 if msg<>'12000000-0000-4000-8000-000000000001' or a->'selection'->>'targetSessionId'<>'target' then raise exception 'wrong first request'; end if;
 b:=public.claim_registration_move_interest()->'request';
 if b->>'id'<>'12000000-0000-4000-8000-000000000002' then raise exception 'wrong second request'; end if;
 if public.claim_registration_move_interest()->'request'<>'null'::jsonb then raise exception 'live lease exposed'; end if;
 update public.registration_move_interest_receipts set lease_until=now()-interval '1 second' where message_id=msg;
 again:=public.claim_registration_move_interest()->'request';
 if again->>'id'<>msg::text or (again->>'claimId')::uuid=lease or (again->>'attempts')::int<>2 then raise exception 'lease recovery failed'; end if;
 denied:=false;
 begin perform public.ack_registration_move_interest(msg,lease);
 exception when others then denied:=SQLERRM='move_request_claim_unavailable'; end;
 if not denied then raise exception 'stale lease accepted'; end if;
 receipt:=public.ack_registration_move_interest(msg,(again->>'claimId')::uuid);
 if receipt is distinct from public.ack_registration_move_interest(msg,(again->>'claimId')::uuid) then raise exception 'ack retry changed receipt'; end if;
 if jsonb_array_length(public.registration_move_interest_pending())<>0 then raise exception 'acked request leaked'; end if;
 if public.claim_registration_move_interest()->'request'<>'null'::jsonb then raise exception 'acked request redelivered'; end if;
 if (select count(*) from public.landerware_messages where delivery_status='pending')<>3 then raise exception 'ack changed email/interest record'; end if;
end $$;
rollback;
