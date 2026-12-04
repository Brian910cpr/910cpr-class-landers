-- Draft adapter for calendar-owned holds. Requires the native offer publication
-- schema and trusted publisher / payment adapters. Do not apply to production
-- merely to enable a button: the three adapters are a single release unit.
create table lw_offer_events.bookable_offer (
  offer_id text primary key check (offer_id ~ '^lw-offer-v2-[0-9a-f]{64}$'),
  source_revision bigint not null,
  course_id uuid not null,
  location_id uuid not null,
  instructor_id uuid not null,
  resource_id uuid not null,
  choice_scope text not null check (length(choice_scope) between 1 and 160),
  class_session_id uuid,
  starts_at timestamptz not null,
  ends_at timestamptz not null,
  occupied_from timestamptz not null,
  occupied_until timestamptz not null,
  valid_until timestamptz not null,
  remaining_seats integer not null check (remaining_seats between 1 and 100),
  unit_cents integer not null check (unit_cents between 1 and 1000000),
  currency text not null check (currency='usd'),
  constraint valid_interval check (
    occupied_from <= starts_at and starts_at < ends_at and ends_at <= occupied_until
  )
);
create table lw_offer_events.offer_hold (
  id uuid primary key,
  offer_id text not null,
  choice_scope text not null,
  instructor_id uuid not null,
  resource_id uuid not null,
  occupied tstzrange not null,
  quantity integer not null check(quantity between 1 and 10),
  final_cents integer not null check(final_cents > 0),
  currency text not null check(currency='usd'),
  snapshot jsonb not null,
  expires_at timestamptz not null,
  state text not null default 'held' check(state in ('held','paid','unpaid_released')),
  checkout_id text unique,
  payment_intent_id text unique,
  constraint paid_has_provider_evidence check (
    state <> 'paid' or (checkout_id is not null and payment_intent_id is not null)
  )
);
create index offer_hold_active_offer on lw_offer_events.offer_hold(offer_id) where state='held';
create index offer_hold_active_scope on lw_offer_events.offer_hold(choice_scope) where state='held';
revoke all on lw_offer_events.bookable_offer, lw_offer_events.offer_hold from public, anon, authenticated;
grant select, insert, update, delete on lw_offer_events.bookable_offer to service_role;
grant select, insert, update on lw_offer_events.offer_hold to service_role;

-- Lock the same calendar revision before any lifecycle write. The trigger
-- keeps all bundle formats fenced. Exact quote/claim paths additionally check live
-- holds, so a hold alone need not block every other course or date.
create function lw_offer_events.invalidate_offer_hold()
returns trigger language plpgsql security invoker set search_path='' as $$
begin
  if tg_op='UPDATE' and new.state='paid' then
    update lw_offer_events.publication
       set canonical_revision=source_revision+1, source_revision=source_revision+1 where singleton;
  else
    update lw_offer_events.publication set source_revision=source_revision+1 where singleton;
  end if;
  return new;
end;
$$;
revoke all on function lw_offer_events.invalidate_offer_hold() from public, anon, authenticated;
grant execute on function lw_offer_events.invalidate_offer_hold() to service_role;
create trigger offer_hold_inserted after insert on lw_offer_events.offer_hold
for each row execute function lw_offer_events.invalidate_offer_hold();
create trigger offer_hold_state_changed after update of state on lw_offer_events.offer_hold
for each row when(old.state is distinct from new.state)
execute function lw_offer_events.invalidate_offer_hold();

-- A held offer also hides its own retry CTA until fresh capacity is published.
-- Expired but unreconciled holds still block; paid transitions require a fresh
-- canonical snapshot. Calendar and checkout never assume expiry means unpaid.
create function lw_offer_events.has_published_hold_conflict(o lw_offer_events.bookable_offer)
returns boolean language sql stable security invoker set search_path='' as $$
 select exists(select 1 from lw_offer_events.offer_hold h where h.state='held'
   and (h.offer_id=o.offer_id or h.choice_scope=o.choice_scope or
     ((h.instructor_id=o.instructor_id or h.resource_id=o.resource_id)
      and h.occupied && pg_catalog.tstzrange(o.occupied_from,o.occupied_until,'[)'))));
$$;
revoke all on function lw_offer_events.has_published_hold_conflict(lw_offer_events.bookable_offer) from public, anon, authenticated;
grant execute on function lw_offer_events.has_published_hold_conflict(lw_offer_events.bookable_offer) to service_role;

-- Service-side only. Caller prices options via the existing catalog before
-- invoking this bridge; this pilot claims base-fee checkout only.
-- Publisher stages the offer rows and publishes that exact revision together.
-- remaining_seats is canonical capacity minus seats already registered,
-- not minus these holds, which are counted here.
create function lw_offer_events.claim_calendar_offer(
  p_intent uuid,p_offer_id text,p_quantity integer,p_seen_unit_cents integer
) returns lw_offer_events.offer_hold
language plpgsql security invoker set search_path='' as $$
declare
  v_pub lw_offer_events.publication;
  v_offer lw_offer_events.bookable_offer;
  v_hold lw_offer_events.offer_hold;
  v_reserved integer;
  v_now timestamptz;
begin
  if p_intent is null or p_offer_id is null or p_quantity is null or p_quantity not between 1 and 10
    or p_seen_unit_cents is null or p_seen_unit_cents <= 0 then raise exception 'invalid_offer_claim'; end if;
  select * into strict v_pub from lw_offer_events.publication where singleton for update;
  select * into v_hold from lw_offer_events.offer_hold where id=p_intent;
  if found then
    if v_hold.offer_id <> p_offer_id or v_hold.quantity <> p_quantity
       or v_hold.final_cents <> p_quantity::bigint*p_seen_unit_cents then raise exception 'offer_intent_conflict'; end if;
    return v_hold;
  end if;
  v_now:=pg_catalog.clock_timestamp();
  if v_pub.published_revision is null or v_pub.published_revision < v_pub.canonical_revision or
     v_pub.valid_until is null or v_pub.valid_until <= v_now then raise exception 'calendar_refresh_required'; end if;
  select * into v_offer from lw_offer_events.bookable_offer
    where offer_id=p_offer_id and source_revision=v_pub.published_revision
      and starts_at>v_now and valid_until>v_now;
  if not found then raise exception 'calendar_offer_unavailable'; end if;
  if v_offer.unit_cents <> p_seen_unit_cents then raise exception 'calendar_offer_price_changed'; end if;
  if v_pub.published_revision <> v_pub.source_revision and
     exists(select 1 from lw_offer_events.offer_hold h where h.state='held' and h.offer_id=p_offer_id)
     then raise exception 'calendar_refresh_required'; end if;
  if exists(select 1 from lw_offer_events.offer_hold h where h.state='held' and h.offer_id<>p_offer_id
    and (h.choice_scope=v_offer.choice_scope or
      ((h.instructor_id=v_offer.instructor_id or h.resource_id=v_offer.resource_id)
       and h.occupied && pg_catalog.tstzrange(v_offer.occupied_from,v_offer.occupied_until,'[)'))))
    then raise exception 'calendar_offer_conflict'; end if;
  select coalesce(sum(quantity),0)::integer into v_reserved from lw_offer_events.offer_hold
    where state='held' and offer_id=p_offer_id;
  if p_quantity+v_reserved>v_offer.remaining_seats then raise exception 'calendar_offer_full'; end if;
  insert into lw_offer_events.offer_hold(id,offer_id,choice_scope,instructor_id,resource_id,occupied,
    quantity,final_cents,currency,snapshot,expires_at)
  values(p_intent,p_offer_id,v_offer.choice_scope,v_offer.instructor_id,v_offer.resource_id,
    pg_catalog.tstzrange(v_offer.occupied_from,v_offer.occupied_until,'[)'),
    p_quantity,v_offer.unit_cents*p_quantity,v_offer.currency,pg_catalog.to_jsonb(v_offer),v_now+interval '15 minutes')
  returning * into v_hold;
  return v_hold;
end;
$$;
revoke all on function lw_offer_events.claim_calendar_offer(uuid,text,integer,integer) from public, anon, authenticated;
grant execute on function lw_offer_events.claim_calendar_offer(uuid,text,integer,integer) to service_role;
