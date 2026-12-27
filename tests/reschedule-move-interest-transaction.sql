-- Synthetic fixture only. No production data, transfer, or email.
begin;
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
