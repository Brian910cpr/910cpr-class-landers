-- Private, staged read shared by the exact quote and all bookable offer views.
-- Competing times are filtered against committed holds, not a second schedule.
create view lw_offer_events.visible_published_offers with (security_invoker = true) as
 select b.offer_id,b.starts_at,b.ends_at,b.unit_cents,b.currency,
        o->>'course' as course,o->>'location' as location,(o->>'seatCount')::integer as seat_count,
        case when b.course_id='23dfcfa7-4224-46ed-8d45-64d43d5425db'::uuid
          and o->>'courseId'='209809' then '209809' end as public_course_id
 from lw_offer_events.publication p
 join lw_offer_events.bookable_offer b on b.source_revision=p.published_revision
 cross join lateral jsonb_array_elements(p.web->'offers') o
 where p.singleton and p.published_revision >= p.canonical_revision
   and p.valid_until>statement_timestamp() and not lw_offer_events.has_published_hold_conflict(b)
   and o->>'offerId'=b.offer_id and b.currency='usd'
   and b.valid_until>statement_timestamp() and b.starts_at>statement_timestamp()
   and o->'amountCents'=to_jsonb(b.unit_cents)
   and (o->>'seatCount')::integer between 1 and b.remaining_seats
   and nullif(o->>'course','') is not null and nullif(o->>'location','') is not null;
revoke all on lw_offer_events.visible_published_offers from public,anon,authenticated;
grant select on lw_offer_events.visible_published_offers to service_role;

create function lw_offer_events.lookup_published_offer_checkout(p_offer text)
returns jsonb language sql stable security invoker set search_path='' as $$
 select jsonb_strip_nulls(jsonb_build_object('offerId',offer_id,'course',course,'location',location,
   'startsAt',starts_at,'endsAt',ends_at,'amountCents',unit_cents,'seatCount',seat_count,'courseId',public_course_id))
 from lw_offer_events.visible_published_offers where offer_id=p_offer;
$$;
revoke all on function lw_offer_events.lookup_published_offer_checkout(text) from public,anon,authenticated;
grant execute on function lw_offer_events.lookup_published_offer_checkout(text) to service_role;

-- One database snapshot per response. Null distinguishes stale/dirty from a
-- valid catalog with zero bookable offers. No resource, instructor, or PII.
create function lw_offer_events.read_scoped_offer_feed()
returns jsonb language sql stable security invoker set search_path='' as $$
 select jsonb_build_object('revision',p.source_revision,'observedAt',p.observed_at,'validUntil',p.valid_until,
   'offers',coalesce((select jsonb_agg(jsonb_strip_nulls(jsonb_build_object('offerId',v.offer_id,'course',v.course,'location',v.location,
     'startsAt',v.starts_at,'endsAt',v.ends_at,'amountCents',v.unit_cents,'seatCount',v.seat_count,'courseId',v.public_course_id))
       order by v.starts_at,v.offer_id) from lw_offer_events.visible_published_offers v),'[]'::jsonb))
 from lw_offer_events.publication p
 where p.singleton and p.published_revision>=p.canonical_revision and p.valid_until>statement_timestamp()
   and p.observed_at is not null and jsonb_typeof(p.web->'offers')='array';
$$;
revoke all on function lw_offer_events.read_scoped_offer_feed() from public,anon,authenticated;
grant execute on function lw_offer_events.read_scoped_offer_feed() to service_role;

-- Lightweight second read for the scoped feed response. An absent value is
-- distinct from revision zero. Never coerce NULL to zero in the adapter.
create function lw_offer_events.read_scoped_offer_revision()
returns jsonb language sql stable security invoker set search_path='' as $$
 select to_jsonb(p.source_revision)
 from lw_offer_events.publication p
 where p.singleton and p.published_revision>=p.canonical_revision and p.valid_until>statement_timestamp()
   and p.observed_at is not null and jsonb_typeof(p.web->'offers')='array';
$$;
revoke all on function lw_offer_events.read_scoped_offer_revision() from public,anon,authenticated;
grant execute on function lw_offer_events.read_scoped_offer_revision() to service_role;
