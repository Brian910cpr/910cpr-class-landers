-- Disposable fixture only. Invoke with a server-validated option projection.
-- An existing base-only hold cannot be upgraded and a paid hold cannot be edited.
create function lw_offer_events.claim_sandbox_manual_option_hold(
 p_order uuid,p_offer text,p_quantity integer,p_base integer,p_projection jsonb
) returns lw_offer_events.offer_hold language plpgsql security invoker set search_path='' as $$
declare h lw_offer_events.offer_hold; v_total integer;
begin
 if p_order is null or p_offer is null or p_quantity is null or p_quantity not between 1 and 10
   or p_base is null or p_base not between 1 and 1000000
   or coalesce(p_projection->>'total','') !~ '^[1-9][0-9]{0,6}$'
   or jsonb_typeof(p_projection->'students') is distinct from 'array'
 then raise exception 'sandbox_option_projection_mismatch'; end if;
 v_total:=(p_projection->>'total')::integer;
 if v_total<p_base*p_quantity then raise exception 'sandbox_option_projection_mismatch'; end if;
 if exists(select 1 from jsonb_array_elements(p_projection->'students') s
    where case when coalesce(s->>'unit_amount','') ~ '^[1-9][0-9]{0,6}$'
          then (s->>'unit_amount')::integer<p_base else true end)
 then raise exception 'sandbox_option_projection_mismatch'; end if;
 perform 1 from lw_offer_events.publication where singleton for update;
 if not found then raise exception 'sandbox_option_fence_missing'; end if;
 select * into h from lw_offer_events.offer_hold where id=p_order for update;
 if found then
   if h.offer_id<>p_offer or h.quantity<>p_quantity
      or h.snapshot->'unit_cents' is distinct from to_jsonb(p_base)
      or h.final_cents<>v_total
      or not exists(select 1 from lw_offer_events.sandbox_manual_option_snapshot where order_id=h.id)
   then raise exception 'offer_intent_conflict'; end if;
 else
   h:=lw_offer_events.claim_calendar_offer(p_order,p_offer,p_quantity,p_base);
   update lw_offer_events.offer_hold set final_cents=v_total where id=h.id returning * into h;
 end if;
 perform lw_offer_events.freeze_sandbox_manual_option_snapshot(h.id,p_projection);
 return h;
end;
$$;
revoke all on function lw_offer_events.claim_sandbox_manual_option_hold(uuid,text,integer,integer,jsonb) from public,anon,authenticated;
grant execute on function lw_offer_events.claim_sandbox_manual_option_hold(uuid,text,integer,integer,jsonb) to service_role;
