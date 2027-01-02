
-- Run after loading the migration into a disposable database. Rolls back all fixture rows and never calls Stripe.
begin;
do $$ begin
 if (select count(*) from public.osha_outreach_catalog)<>8 or exists(select 1 from public.osha_outreach_catalog where enabled) then raise exception 'catalog not seeded safely'; end if;
end $$;
update public.osha_outreach_catalog set enabled=true;
do $$
declare o public.osha_outreach_orders; retry public.osha_outreach_orders; paid boolean;
  k uuid:=gen_random_uuid(); students jsonb:='[{"first":"Test","last":"One","email":"a@example.test","variant":"10:construction:en"},{"first":"Test","last":"Two","email":"b@example.test","variant":"30:general-industry:es"}]';
begin
 if has_table_privilege('anon','public.osha_outreach_fulfillment','SELECT') or
    has_function_privilege('anon','public.osha_outreach_settle(uuid,text,text,text,integer,boolean)','EXECUTE') then raise exception 'anon access'; end if;
 o:=public.osha_outreach_prepare(k,'a@example.test',students,false,22000);
 retry:=public.osha_outreach_prepare(k,'a@example.test',students,false,22000);
 if retry.id<>o.id or o.amount<>22000 then raise exception 'order mismatch'; end if;
 if exists(select 1 from public.osha_outreach_fulfillment where order_id=o.id) then raise exception 'early fulfillment'; end if;
 perform public.osha_outreach_bind(o.id,'cs_test_fixture',false);
 begin
  perform public.osha_outreach_settle(o.id,'cs_test_fixture','pi_fixture','evt_wrong','1',false);
  raise exception 'accepted wrong amount';
 exception when others then if sqlerrm<>'payment_mismatch' then raise; end if; end;
 paid:=public.osha_outreach_settle(o.id,'cs_test_fixture','pi_fixture','evt_first',22000,false);
 if not paid then raise exception 'no settlement'; end if;
 paid:=public.osha_outreach_settle(o.id,'cs_test_fixture','pi_fixture','evt_first',22000,false);
 if paid then raise exception 'replayed settlement'; end if;
 paid:=public.osha_outreach_settle(o.id,'cs_test_fixture','pi_fixture','evt_retry',22000,false);
 if paid then raise exception 'new event replayed settlement'; end if;
 if (select array_agg(hsi_sku order by position) from public.osha_outreach_fulfillment where order_id=o.id) is distinct from array['EC-OSHA10CON','EC-OSHA30GENSP'] then
  raise exception 'wrong order-specific fulfillment';
 end if;
end $$;
rollback;
