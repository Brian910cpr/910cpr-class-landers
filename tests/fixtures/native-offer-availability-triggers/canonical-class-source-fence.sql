-- Disposable staging fixture. Serializes canonical schedule mutations with
-- offer publication so a worker cannot publish a snapshot predating a blocker.
create function lw_offer_events.fence_operational_class_write()
returns trigger language plpgsql security invoker set search_path='' as $$
declare
  old_op boolean:=false;
  new_op boolean:=false;
  v_interval tstzrange;
begin
  if tg_op<>'INSERT' then old_op:=old.record_scope is not distinct from 'operational'; end if;
  if tg_op<>'DELETE' then new_op:=new.record_scope is not distinct from 'operational'; end if;
  if not old_op and not new_op then return null; end if;
  if tg_op='UPDATE' then
    if (old.record_scope,old.status,old.visibility,old.registration_status,old.course_id,old.start_at,old.end_at,
        old.consumption_start_at,old.consumption_end_at,old.lead_instructor_id,old.location_id,old.resource_id,
        old.max_students,old.price,old.source_offer_id)
       is not distinct from
       (new.record_scope,new.status,new.visibility,new.registration_status,new.course_id,new.start_at,new.end_at,
        new.consumption_start_at,new.consumption_end_at,new.lead_instructor_id,new.location_id,new.resource_id,
        new.max_students,new.price,new.source_offer_id)
    then return null; end if;
  end if;

  perform 1 from lw_offer_events.publication where singleton for update;

  -- An existing paid anchor move/cancellation/identity change invalidates prior
  -- promises for that offer, never the already-seated registrations.
  if old_op and old.source_offer_id is not null then
    update lw_offer_events.promotion_grant g set revoked_at=clock_timestamp()
      where g.offer_id=old.source_offer_id and g.revoked_at is null;
  end if;
  if new_op and new.status in ('scheduled','active','confirmed') then
    v_interval:=tstzrange(coalesce(new.consumption_start_at,new.start_at),
      coalesce(new.consumption_end_at,new.end_at),'[)');
    update lw_offer_events.promotion_grant g set revoked_at=clock_timestamp()
      where g.revoked_at is null and g.occupied && v_interval
        and (g.instructor_id=new.lead_instructor_id or g.resource_id=new.resource_id
          or (new.resource_id is null and g.location_id=new.location_id))
        and not (tg_op='INSERT' and new.source_offer_id is not distinct from g.offer_id
          and new.course_id is not distinct from g.course_id
          and new.location_id is not distinct from g.location_id
          and new.resource_id is not distinct from g.resource_id
          and new.lead_instructor_id is not distinct from g.instructor_id
          and new.start_at is not distinct from g.starts_at
          and new.end_at is not distinct from g.ends_at and v_interval=g.occupied
          and exists(select 1 from lw_offer_events.offer_hold h
            join lw_offer_events.paid_offer_reconciliation p on p.order_id=h.id
            where h.offer_id=g.offer_id and h.state='held'
              and p.result in ('seating','payment_review')
              and p.checkout_id=h.checkout_id and p.payment_intent_id=h.payment_intent_id));
  end if;
  update lw_offer_events.publication set canonical_revision=source_revision+1, source_revision=source_revision+1 where singleton;
  return null;
end;
$$;
revoke all on function lw_offer_events.fence_operational_class_write() from public,anon,authenticated;
grant execute on function lw_offer_events.fence_operational_class_write() to service_role;
create trigger native_offer_fence_operational_class_write
after insert or update or delete on public.class_sessions
for each row execute function lw_offer_events.fence_operational_class_write();
