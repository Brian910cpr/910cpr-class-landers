-- Staging only. A private, bounded queue for the one known transient paid
-- seating failure. A claim commits before any Stripe read or paid application.
alter table lw_offer_events.paid_offer_reconciliation
  add column retry_attempts integer not null default 0 check (retry_attempts between 0 and 3),
  add column retry_after timestamptz not null default (clock_timestamp() + interval '1 minute');

create function lw_offer_events.claim_busy_paid_seating_retries(p_limit integer)
returns table(order_id uuid, checkout_id text, attempt integer)
language plpgsql security invoker set search_path='' as $$
begin
  if p_limit is null or p_limit not between 1 and 10 then
    raise exception 'invalid_paid_retry_limit';
  end if;
  return query
    with candidates as (
      select r.order_id from lw_offer_events.paid_offer_reconciliation r
      where r.result='payment_review' and r.reason='canonical_promotion_concurrent_schedule_write'
        and r.retry_attempts<3 and r.retry_after<=clock_timestamp()
      order by r.retry_after,r.order_id limit p_limit for update skip locked
    )
    update lw_offer_events.paid_offer_reconciliation r
    set retry_attempts=r.retry_attempts+1,
        retry_after=clock_timestamp() + interval '2 minutes' * (r.retry_attempts+1)
    from candidates c where r.order_id=c.order_id
    returning r.order_id,r.checkout_id,r.retry_attempts;
end;
$$;
revoke all on function lw_offer_events.claim_busy_paid_seating_retries(integer) from public,anon,authenticated;
grant execute on function lw_offer_events.claim_busy_paid_seating_retries(integer) to service_role;
