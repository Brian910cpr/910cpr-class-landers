-- Candidate: no production rollout while the hold-first payment path is unverified.
-- This private queue carries invalidations, never reusable checkout or customer data.
create schema if not exists lw_offer_events;
revoke all on schema lw_offer_events from public, anon, authenticated;
grant usage on schema lw_offer_events to service_role;

create table lw_offer_events.availability_dirty (
  class_session_id uuid primary key,
  generation bigint not null default 1 check (generation > 0),
  dirty boolean not null default true,
  changed_at timestamptz not null default clock_timestamp()
);
create index availability_dirty_pending
  on lw_offer_events.availability_dirty (changed_at, class_session_id) where dirty;
revoke all on lw_offer_events.availability_dirty from public, anon, authenticated;
grant select, insert, update on lw_offer_events.availability_dirty to service_role;

-- Existing anchors can join the pilot by explicit private opt-in. No backfill.
create table lw_offer_events.existing_anchor_scope (
  class_session_id uuid primary key
);
revoke all on lw_offer_events.existing_anchor_scope from public, anon, authenticated;
grant select on lw_offer_events.existing_anchor_scope to service_role;

create function lw_offer_events.in_scope(p_id uuid)
returns boolean language sql stable security invoker set search_path = '' as $$
  select exists (select 1 from public.native_checkout_generated_sessions w where w.class_session_id = p_id)
      or exists (select 1 from lw_offer_events.existing_anchor_scope a where a.class_session_id = p_id);
$$;
revoke all on function lw_offer_events.in_scope(uuid) from public, anon, authenticated;
grant execute on function lw_offer_events.in_scope(uuid) to service_role;

create function lw_offer_events.mark_dirty(p_id uuid)
returns void language sql security invoker set search_path = '' as $$
  insert into lw_offer_events.availability_dirty (class_session_id) values (p_id)
  on conflict (class_session_id) do update
    set generation = lw_offer_events.availability_dirty.generation + 1,
        dirty = true, changed_at = pg_catalog.clock_timestamp();
$$;
revoke all on function lw_offer_events.mark_dirty(uuid) from public, anon, authenticated;
grant execute on function lw_offer_events.mark_dirty(uuid) to service_role;

create function lw_offer_events.checkout_transition()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
  -- Some existing holds have two equivalent states; don't rebuild twice when
  -- the payment URL is attached. A moved hold invalidates both sessions.
  if tg_op = 'UPDATE' then
    if old.class_session_id is distinct from new.class_session_id
       and old.class_session_id is not null
       and lw_offer_events.in_scope(old.class_session_id) then
      perform lw_offer_events.mark_dirty(old.class_session_id);
    end if;
    if old.class_session_id is not distinct from new.class_session_id
       and (old.status = new.status
            or (old.status in ('held','checkout_open')
                and new.status in ('held','checkout_open')))
       and old.hold_expires_at is not distinct from new.hold_expires_at
       and old.paid_at is not distinct from new.paid_at then
      return new;
    end if;
  end if;
  if new.class_session_id is not null
     and new.status in ('held','checkout_open','paid','expired','cancelled','canceled')
     and lw_offer_events.in_scope(new.class_session_id) then
    -- Expired/canceled rows only invalidate. The publisher must not reopen
    -- availability without confirmed Stripe closure and a fresh conflict check.
    perform lw_offer_events.mark_dirty(new.class_session_id);
  end if;
  return new;
end;
$$;
revoke all on function lw_offer_events.checkout_transition() from public, anon, authenticated;
grant execute on function lw_offer_events.checkout_transition() to service_role;

create trigger native_offer_checkout_transition
after insert or update of status, class_session_id, hold_expires_at, paid_at
on public.landerware_public_orders
for each row execute function lw_offer_events.checkout_transition();

create function lw_offer_events.session_transition()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
  if tg_op = 'UPDATE' and old.state is not distinct from new.state then return new; end if;
  perform lw_offer_events.mark_dirty(new.class_session_id);
  return new;
end;
$$;
revoke all on function lw_offer_events.session_transition() from public, anon, authenticated;
grant execute on function lw_offer_events.session_transition() to service_role;

create trigger native_offer_session_transition
after insert or update of state on public.native_checkout_generated_sessions
for each row execute function lw_offer_events.session_transition();


create function lw_offer_events.class_transition()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
  if lw_offer_events.in_scope(new.id) then perform lw_offer_events.mark_dirty(new.id); end if;
  return new;
end;
$$;
revoke all on function lw_offer_events.class_transition() from public, anon, authenticated;
grant execute on function lw_offer_events.class_transition() to service_role;

create trigger native_offer_class_transition
after update of start_at, end_at, lead_instructor_id, resource_id, location_id,
  visibility, status, registration_status, max_students, price, consumption_start_at, consumption_end_at
on public.class_sessions
for each row when (
  (old.start_at, old.end_at, old.lead_instructor_id, old.resource_id,
    old.location_id, old.visibility, old.status, old.registration_status, old.max_students,
    old.price, old.consumption_start_at, old.consumption_end_at)
  is distinct from
  (new.start_at, new.end_at, new.lead_instructor_id, new.resource_id,
    new.location_id, new.visibility, new.status, new.registration_status, new.max_students,
    new.price, new.consumption_start_at, new.consumption_end_at)
) execute function lw_offer_events.class_transition();
