-- Provider lifecycle for calendar-owned holds, installed with calendar-hold-first.sql.
-- Functions are private: only the service adapter may attest to Stripe state.
alter table lw_offer_events.offer_hold add column checkout_create_started_at timestamptz;
alter table lw_offer_events.offer_hold add constraint checkout_requires_started_intent
  check (checkout_id is null or checkout_create_started_at is not null);

create function lw_offer_events.begin_offer_checkout(p_hold uuid)
returns lw_offer_events.offer_hold
language plpgsql security invoker set search_path='' as $$
declare
  h lw_offer_events.offer_hold;
  pilot_ready boolean;
begin
  perform 1 from lw_offer_events.publication where singleton for update;
  select * into strict h from lw_offer_events.offer_hold where id=p_hold for update;
  if h.state<>'held' or h.expires_at<=pg_catalog.clock_timestamp() then raise exception 'hold_unavailable'; end if;
  -- A paused reviewed room must also fence a previously created offer hold,
  -- not only new holds. Only the exact pilot profile uses the optional gate.
  -- Keep the existing token/evidence intact for bind, expiry and paid review.
  if h.snapshot->>'course_id'='23dfcfa7-4224-46ed-8d45-64d43d5425db' then
    if pg_catalog.to_regprocedure('lw_offer_events.heartsaver_pilot_room_accepts_checkout(uuid)') is null then
      raise exception 'held_room_unavailable';
    end if;
    execute 'select lw_offer_events.heartsaver_pilot_room_accepts_checkout($1)'
      into pilot_ready using h.resource_id;
    if pilot_ready is distinct from true then raise exception 'held_room_unavailable'; end if;
  end if;
  if h.checkout_create_started_at is null then
    update lw_offer_events.offer_hold set checkout_create_started_at=pg_catalog.clock_timestamp()
      where id=p_hold returning * into h;
  end if;
  return h;
end;
$$;

-- Provider session bindings are write-once. An already-started request may
-- bind after the local deadline to preserve a Stripe recovery target, but a
-- completed or released order will never accept a different binding.
create function lw_offer_events.bind_offer_checkout(p_hold uuid,p_checkout text)
returns boolean language plpgsql security invoker set search_path='' as $$
declare h lw_offer_events.offer_hold; pilot_ready boolean;
begin
  if p_checkout is null or p_checkout !~ '^cs_(test|live)_[a-zA-Z0-9]{1,250}$' then return false; end if;
  perform 1 from lw_offer_events.publication where singleton for update;
  select * into h from lw_offer_events.offer_hold where id=p_hold for update;
  if not found or h.state<>'held' or h.checkout_create_started_at is null then return false; end if;
  if h.checkout_id is not null and h.checkout_id is distinct from p_checkout then return false; end if;
  if h.checkout_id is null then
    update lw_offer_events.offer_hold set checkout_id=p_checkout where id=p_hold;
  end if;
  if h.expires_at<=pg_catalog.clock_timestamp() then return false; end if;
  -- Preserve the exact reference for recovery even when a pause lands
  -- during creation, but do not return a redirect from the paused room.
  if h.snapshot->>'course_id'='23dfcfa7-4224-46ed-8d45-64d43d5425db' then
    if pg_catalog.to_regprocedure('lw_offer_events.heartsaver_pilot_room_accepts_checkout(uuid)') is null then return false; end if;
    execute 'select lw_offer_events.heartsaver_pilot_room_accepts_checkout($1)'
      into pilot_ready using h.resource_id;
    return pilot_ready is true;
  end if;
  return true;
exception when unique_violation then return false;
end;
$$;

-- A never-started hold may be released after its deadline. If creation
-- started and was not bound (e.g. timeout), keep the hold for reconciliation.
-- With a known ID, release requires the private worker's fresh exact Stripe
-- read confirming expired + unpaid. The row lock serializes with paid work.
create function lw_offer_events.release_expired_offer_hold(p_hold uuid,p_provider jsonb default null)
returns boolean language plpgsql security invoker set search_path='' as $$
declare h lw_offer_events.offer_hold;
begin
  perform 1 from lw_offer_events.publication where singleton for update;
  select * into h from lw_offer_events.offer_hold where id=p_hold for update;
  if not found or h.state<>'held' or h.expires_at>pg_catalog.clock_timestamp()
    or h.payment_intent_id is not null then return false; end if;
  if h.checkout_create_started_at is not null then
    if h.checkout_id is null or p_provider->>'id' is distinct from h.checkout_id
      or p_provider->>'status' is distinct from 'expired'
      or p_provider->>'payment_status' is distinct from 'unpaid'
      or p_provider->>'mode' is distinct from 'payment'
      or p_provider->>'client_reference_id' is distinct from h.id::text
      or p_provider->>'amount_total' is distinct from h.final_cents::text
      or p_provider->>'currency' is distinct from h.currency then return false;
    end if;
    if pg_catalog.jsonb_typeof(p_provider->'payment_intent') is distinct from 'null' then
      if pg_catalog.jsonb_typeof(p_provider->'payment_intent') is distinct from 'object'
        or coalesce(p_provider #>> '{payment_intent,id}','') !~ '^pi_[A-Za-z0-9_]{1,240} p_provider is not null then
    return false;
  end if;
  update lw_offer_events.offer_hold set state='unpaid_released' where id=p_hold;
  return true;
end;
$$;
revoke all on function lw_offer_events.begin_offer_checkout(uuid),
  lw_offer_events.bind_offer_checkout(uuid,text), lw_offer_events.release_expired_offer_hold(uuid,jsonb)
  from public, anon, authenticated;
grant execute on function lw_offer_events.begin_offer_checkout(uuid),
  lw_offer_events.bind_offer_checkout(uuid,text), lw_offer_events.release_expired_offer_hold(uuid,jsonb)
  to service_role;

        or p_provider #>> '{payment_intent,object}' is distinct from 'payment_intent'
        or p_provider #>> '{payment_intent,status}' is distinct from 'canceled'
        or p_provider #> '{payment_intent,amount}' is distinct from pg_catalog.to_jsonb(h.final_cents)
        or p_provider #>> '{payment_intent,currency}' is distinct from h.currency
        or p_provider #> '{payment_intent,amount_received}' is distinct from '0'::jsonb
        or p_provider #> '{payment_intent,amount_capturable}' is distinct from '0'::jsonb
        or p_provider->'livemode' is distinct from pg_catalog.to_jsonb(pg_catalog.left(h.checkout_id,8) = 'cs_live_')
        or p_provider #> '{payment_intent,livemode}' is distinct from p_provider->'livemode'
        then return false; end if;
    end if;
  elsif p_provider is not null then
    return false;
  end if;
  update lw_offer_events.offer_hold set state='unpaid_released' where id=p_hold;
  return true;
end;
$$;
revoke all on function lw_offer_events.begin_offer_checkout(uuid),
  lw_offer_events.bind_offer_checkout(uuid,text), lw_offer_events.release_expired_offer_hold(uuid,jsonb)
  from public, anon, authenticated;
grant execute on function lw_offer_events.begin_offer_checkout(uuid),
  lw_offer_events.bind_offer_checkout(uuid,text), lw_offer_events.release_expired_offer_hold(uuid,jsonb)
  to service_role;
