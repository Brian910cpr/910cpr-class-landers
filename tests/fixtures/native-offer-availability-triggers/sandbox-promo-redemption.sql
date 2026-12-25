-- Isolated fixture only. Call under the same transaction as the priced hold.
-- This gates finite usage; it does not accept raw codes, price discounts, or write to Stripe.
create table lw_offer_events.sandbox_promo_grant(
 id text primary key, revision text not null, course_id uuid not null,
 active boolean not null, starts_at timestamptz not null, ends_at timestamptz not null,
 max_uses integer not null check(max_uses>0), check(starts_at<ends_at)
);
create table lw_offer_events.sandbox_promo_redemption(
 order_id uuid primary key references lw_offer_events.offer_hold(id),
 grant_id text not null references lw_offer_events.sandbox_promo_grant(id),
 revision text not null, uses integer not null check(uses>0), total integer not null check(total>0)
);
create index sandbox_promo_redemption_grant on lw_offer_events.sandbox_promo_redemption(grant_id);
revoke all on lw_offer_events.sandbox_promo_grant,lw_offer_events.sandbox_promo_redemption from public,anon,authenticated;
grant select on lw_offer_events.sandbox_promo_grant to service_role;
grant update(id) on lw_offer_events.sandbox_promo_grant to service_role;
grant select,insert on lw_offer_events.sandbox_promo_redemption to service_role;

create function lw_offer_events.freeze_sandbox_promo_redemption(
 p_order uuid,p_grant text,p_revision text,p_uses integer,p_total integer
) returns lw_offer_events.sandbox_promo_redemption language plpgsql security invoker set search_path='' as $$
declare h lw_offer_events.offer_hold; g lw_offer_events.sandbox_promo_grant;
        prior lw_offer_events.sandbox_promo_redemption; consumed bigint; ts timestamptz;
begin
 if p_order is null or p_grant is null or p_revision is null or p_uses is null or p_total is null
 then raise exception 'promo_not_eligible'; end if;
 -- Preserve calendar lifecycle lock order, including concurrent release.
 perform 1 from lw_offer_events.publication where singleton for update;
 if not found then raise exception 'promo_not_eligible'; end if;
 select * into h from lw_offer_events.offer_hold where id=p_order for update;
 if not found or h.final_cents<>p_total or p_uses not between 1 and h.quantity or h.state='unpaid_released'
 then raise exception 'promo_not_eligible'; end if;
 select * into prior from lw_offer_events.sandbox_promo_redemption where order_id=p_order;
 if found then
   if prior.grant_id<>p_grant or prior.revision<>p_revision or prior.uses<>p_uses or prior.total<>p_total
   then raise exception 'promo_intent_conflict'; end if;
   return prior;
 end if;
 select * into g from lw_offer_events.sandbox_promo_grant where id=p_grant for update;
 ts:=pg_catalog.clock_timestamp();
 if not found or h.state<>'held' or h.expires_at<=ts or not g.active or g.revision<>p_revision
   or ts<g.starts_at or ts>=g.ends_at or h.snapshot->>'course_id' is distinct from g.course_id::text
 then raise exception 'promo_not_eligible'; end if;
 select coalesce(sum(r.uses),0) into consumed
 from lw_offer_events.sandbox_promo_redemption r join lw_offer_events.offer_hold o on o.id=r.order_id
 where r.grant_id=p_grant and o.state in ('held','paid');
 if consumed+p_uses>g.max_uses then raise exception 'promo_not_eligible'; end if;
 insert into lw_offer_events.sandbox_promo_redemption values(p_order,p_grant,p_revision,p_uses,p_total) returning * into prior;
 return prior;
end;
$$;
revoke all on function lw_offer_events.freeze_sandbox_promo_redemption(uuid,text,text,integer,integer) from public,anon,authenticated;
grant execute on function lw_offer_events.freeze_sandbox_promo_redemption(uuid,text,text,integer,integer) to service_role;
