-- Disposable Sandbox fixture. The private calendar caller must create an
-- option-priced hold and run this in that same transaction before provider work.
-- This routine never reprices a hold, reserves products or authorizes payment.
create table lw_offer_events.sandbox_manual_option_snapshot (
 order_id uuid primary key references lw_offer_events.offer_hold(id),
 projection jsonb not null
);
revoke all on lw_offer_events.sandbox_manual_option_snapshot from public, anon, authenticated;
grant select,insert on lw_offer_events.sandbox_manual_option_snapshot to service_role;

create function lw_offer_events.freeze_sandbox_manual_option_snapshot(p_order uuid,p_projection jsonb)
returns jsonb language plpgsql security invoker set search_path='' as $$
declare h lw_offer_events.offer_hold;
 v_old jsonb;
 v_row jsonb;
 v_total bigint:=0;
 v_idx integer:=0;
begin
 perform 1 from lw_offer_events.publication where singleton for update;
 if not found then raise exception 'sandbox_option_fence_missing'; end if;
 select * into h from lw_offer_events.offer_hold where id=p_order for update;
 if not found or pg_column_size(p_projection)>100000
   or jsonb_typeof(p_projection) is distinct from 'object'
   or jsonb_typeof(p_projection->'students') is distinct from 'array'
   or jsonb_typeof(p_projection->'profileSnapshot'->'inputs') is distinct from 'array'
   or p_projection->'total' is distinct from to_jsonb(h.final_cents)
   or p_projection->'profileSnapshot'->>'offerId' is distinct from h.offer_id
   or jsonb_array_length(p_projection->'students')<>h.quantity
   or jsonb_array_length(p_projection->'profileSnapshot'->'inputs')<>h.quantity
 then raise exception 'sandbox_option_projection_mismatch'; end if;
 for v_row in select value from jsonb_array_elements(p_projection->'students') loop
  if v_row->'selected_options'->'clientIndex' is distinct from to_jsonb(v_idx)
     or coalesce(v_row->>'unit_amount','') !~ '^[1-9][0-9]{0,6}$'
     or jsonb_typeof(v_row->'unit_amount') is distinct from 'number'
     or jsonb_typeof(v_row->'selected_addons') is distinct from 'array'
  then raise exception 'sandbox_option_projection_mismatch'; end if;
  if exists(select 1 from jsonb_array_elements(v_row->'selected_addons') a
      where a->'inventory_required' is distinct from 'false'::jsonb)
  then raise exception 'sandbox_option_inventory_unsupported'; end if;
  v_total:=v_total+(v_row->>'unit_amount')::integer;
  v_idx:=v_idx+1;
 end loop;
 if v_total<>h.final_cents then raise exception 'sandbox_option_projection_mismatch'; end if;
 select projection into v_old from lw_offer_events.sandbox_manual_option_snapshot where order_id=h.id;
 if found then
  if v_old is distinct from p_projection then raise exception 'sandbox_option_snapshot_conflict'; end if;
  return v_old;
 end if;
 if h.state<>'held' or h.expires_at<=clock_timestamp() or h.checkout_create_started_at is not null
    or h.checkout_id is not null or h.payment_intent_id is not null
 then raise exception 'sandbox_option_snapshot_too_late'; end if;
 insert into lw_offer_events.sandbox_manual_option_snapshot values(h.id,p_projection);
 return p_projection;
end;
$$;
revoke all on function lw_offer_events.freeze_sandbox_manual_option_snapshot(uuid,jsonb) from public,anon,authenticated;
grant execute on function lw_offer_events.freeze_sandbox_manual_option_snapshot(uuid,jsonb) to service_role;
