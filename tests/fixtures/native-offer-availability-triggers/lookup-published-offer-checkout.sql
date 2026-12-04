-- Stage with the private publication and calendar hold tables. A browser
-- cannot call this function directly. Does not create a hold or make a class.
create function lw_offer_events.lookup_published_offer_checkout(p_offer text)
returns jsonb language sql stable security invoker set search_path='' as $$
 select jsonb_build_object('offerId',b.offer_id,'course',o->>'course','location',o->>'location',
   'startsAt',b.starts_at,'endsAt',b.ends_at,'amountCents',b.unit_cents,'seatCount',(o->>'seatCount')::integer)
 from lw_offer_events.publication p
 join lw_offer_events.bookable_offer b on b.offer_id=p_offer and b.source_revision=p.published_revision
 cross join lateral jsonb_array_elements(p.web->'offers') o
 where p.singleton and p.published_revision >= p.canonical_revision
   and p.valid_until>clock_timestamp() and not lw_offer_events.has_published_hold_conflict(b)
   and o->>'offerId'=b.offer_id and b.currency='usd'
   and b.valid_until>clock_timestamp() and b.starts_at>clock_timestamp()
   and o->'amountCents'=to_jsonb(b.unit_cents)
   and (o->>'seatCount')::integer between 1 and b.remaining_seats
   and nullif(o->>'course','') is not null and nullif(o->>'location','') is not null;
$$;
revoke all on function lw_offer_events.lookup_published_offer_checkout(text) from public,anon,authenticated;
grant execute on function lw_offer_events.lookup_published_offer_checkout(text) to service_role;
