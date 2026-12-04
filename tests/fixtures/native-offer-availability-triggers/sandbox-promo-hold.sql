-- Sandbox base-price checkout only, no add-on or corporate billing path.
create table lw_offer_events.sandbox_promo_price_rule(
 grant_id text not null references lw_offer_events.sandbox_promo_grant(id),
 revision text not null, method text not null, value integer not null,
 primary key(grant_id,revision),
 check((method='fixed' and value between 1 and 1000000) or
       (method='basis-points' and value between 1 and 10000))
);
create table lw_offer_events.sandbox_promo_priced_seats(
 order_id uuid primary key references lw_offer_events.sandbox_promo_redemption(order_id),
 discounted_indexes integer[] not null, unit_cents integer not null, discount_per_seat integer not null
);
revoke all on lw_offer_events.sandbox_promo_price_rule,lw_offer_events.sandbox_promo_priced_seats from public,anon,authenticated;
grant select on lw_offer_events.sandbox_promo_price_rule to service_role;
grant select,insert on lw_offer_events.sandbox_promo_priced_seats to service_role;

create function lw_offer_events.claim_sandbox_retail_promo_hold(
 p_order uuid,p_offer text,p_quantity integer,p_seen_unit integer,p_grant text,p_revision text,p_indexes integer[]
) returns lw_offer_events.offer_hold
language plpgsql security invoker set search_path='' as $$
declare h lw_offer_events.offer_hold; prior lw_offer_events.sandbox_promo_priced_seats;
 rule lw_offer_events.sandbox_promo_price_rule; indexes integer[]; cut integer; total integer;
begin
 if p_order is null or p_offer is null or p_quantity is null or p_quantity not between 1 and 10
   or p_seen_unit is null or p_seen_unit not between 1 and 1000000 or p_grant is null or p_revision is null
   or coalesce(cardinality(p_indexes),0) not between 1 and p_quantity
   or exists(select 1 from unnest(p_indexes) a where a is null or a<0 or a>=p_quantity)
 then raise exception 'promo_not_eligible'; end if;
 select array_agg(distinct a order by a) into indexes from unnest(p_indexes) a;
 if cardinality(indexes)<>cardinality(p_indexes) then raise exception 'promo_not_eligible'; end if;
 perform 1 from lw_offer_events.publication where singleton for update;
 if not found then raise exception 'promo_not_eligible'; end if;
 select * into h from lw_offer_events.offer_hold where id=p_order for update;
 if found then
   select * into prior from lw_offer_events.sandbox_promo_priced_seats where order_id=p_order;
   if not found or h.offer_id<>p_offer or h.quantity<>p_quantity
      or prior.discounted_indexes<>indexes or prior.unit_cents<>p_seen_unit
   then raise exception 'promo_intent_conflict'; end if;
   perform lw_offer_events.freeze_sandbox_promo_redemption(p_order,p_grant,p_revision,cardinality(indexes),h.final_cents);
   return h;
 end if;
 select * into rule from lw_offer_events.sandbox_promo_price_rule where grant_id=p_grant and revision=p_revision;
 if not found then raise exception 'promo_not_eligible'; end if;
 h:=lw_offer_events.claim_calendar_offer(p_order,p_offer,p_quantity,p_seen_unit);
 cut:=case when rule.method='fixed' then least(p_seen_unit,rule.value)
       else ((p_seen_unit::bigint*rule.value)/10000)::integer end;
 total:=h.final_cents-cut*cardinality(indexes);
 if cut<=0 or total<=0 then raise exception 'promo_not_eligible'; end if;
 update lw_offer_events.offer_hold set final_cents=total where id=p_order returning * into h;
 perform lw_offer_events.freeze_sandbox_promo_redemption(p_order,p_grant,p_revision,cardinality(indexes),h.final_cents);
 insert into lw_offer_events.sandbox_promo_priced_seats values(p_order,indexes,p_seen_unit,cut);
 return h;
end;
$$;
revoke all on function lw_offer_events.claim_sandbox_retail_promo_hold(uuid,text,integer,integer,text,text,integer[]) from public,anon,authenticated;
grant execute on function lw_offer_events.claim_sandbox_retail_promo_hold(uuid,text,integer,integer,text,text,integer[]) to service_role;

-- Only use this Sandbox wrapper after the customer reviews the discounted total.
-- A mismatch aborts the statement, including grant use reservation and any new hold.
create function lw_offer_events.claim_sandbox_retail_promo_hold_reviewed(
 p_order uuid,p_offer text,p_quantity integer,p_seen_unit integer,p_grant text,p_revision text,p_indexes integer[],p_reviewed_cents integer
) returns lw_offer_events.offer_hold
language plpgsql security invoker set search_path='' as $$
declare h lw_offer_events.offer_hold;
begin
 if p_reviewed_cents is null or p_reviewed_cents not between 1 and 10000000 then
  raise exception 'calendar_offer_price_changed';
 end if;
 h:=lw_offer_events.claim_sandbox_retail_promo_hold(p_order,p_offer,p_quantity,p_seen_unit,p_grant,p_revision,p_indexes);
 if h.final_cents is distinct from p_reviewed_cents then raise exception 'calendar_offer_price_changed'; end if;
 return h;
end;
$$;
revoke all on function lw_offer_events.claim_sandbox_retail_promo_hold_reviewed(uuid,text,integer,integer,text,text,integer[],integer) from public,anon,authenticated;
grant execute on function lw_offer_events.claim_sandbox_retail_promo_hold_reviewed(uuid,text,integer,integer,text,text,integer[],integer) to service_role;
