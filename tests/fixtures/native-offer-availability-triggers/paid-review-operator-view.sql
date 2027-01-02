-- Draft fixture only. No sender, refund, release or production migration.
create view lw_offer_events.paid_review_operator_queue
with (security_invoker = true) as
select order_id,
       case when reason='canonical_promotion_concurrent_schedule_write'
            then 'retry_exhausted' else 'manual_review_required' end as task_reason,
       retry_attempts
from lw_offer_events.paid_offer_reconciliation
where result='payment_review' and payment_intent_id is not null and reason is not null
  and (reason<>'canonical_promotion_concurrent_schedule_write'
       or (retry_attempts=3 and retry_after<=clock_timestamp()));

revoke all on lw_offer_events.paid_review_operator_queue from public,anon,authenticated;
grant select on lw_offer_events.paid_review_operator_queue to service_role;
