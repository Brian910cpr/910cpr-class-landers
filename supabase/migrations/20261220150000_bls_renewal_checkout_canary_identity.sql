-- Bind one existing BLS Renewal session to a stable native checkout identity.
--
-- This deliberately does not activate the checkout profile, publish a CTA,
-- enable confirmation delivery, or change the session's capacity/occupancy.
-- Activation remains a separate, reversible canary step after hosted Stripe
-- test-mode success, replay, failure/expiry, and controlled-mail proof.
begin;
set local lock_timeout = '2s';
set local statement_timeout = '20s';

do $canary$
declare
  v_session public.class_sessions;
  v_course public.courses;
  v_profile public.landerware_registration_profiles;
  v_catalog public.landerware_registration_catalog;
  v_expected_external_id constant text := 'lw-83b77a8a-5353-4192-a4f5-7d313de1501a';
begin
  select * into strict v_session
  from public.class_sessions
  where id = '83b77a8a-5353-4192-a4f5-7d313de1501a'::uuid
  for update;

  select * into strict v_course
  from public.courses
  where id = v_session.course_id;

  select * into strict v_profile
  from public.landerware_registration_profiles
  where profile_key = 'native_bls_359474_v1'
    and version = 2
  for share;

  select * into strict v_catalog
  from public.landerware_registration_catalog
  where course_id = '359474'
    and active
  for share;

  if v_course.enrollware_course_id is distinct from '359474'
    or v_course.course_key is distinct from 'aha-bls-provider-renewal'
    or v_course.registration_profile_key is distinct from v_profile.profile_key
    or v_session.record_scope is distinct from 'operational'
    or v_session.registration_backend is distinct from 'landerware'
    or v_session.registration_status is distinct from 'open'
    or v_session.visibility is distinct from 'public'
    or v_session.status not in ('scheduled', 'active')
    or v_session.start_at is distinct from '2026-12-23 18:00:00+00'::timestamptz
    or v_session.end_at is distinct from '2026-12-23 20:00:00+00'::timestamptz
    or v_session.lead_instructor_id is null
    or v_session.location_id is null
    or v_session.max_students is null
    or v_session.max_students < 1
    or v_profile.active is not false
    or v_profile.registration_mode is distinct from 'native_public_checkout'
    or v_profile.course_id is distinct from v_course.course_key
    or v_profile.form_schema->>'schemaVersion' is distinct from 'native-checkout.form.v1'
    or v_profile.form_schema->>'inventory_kind' is distinct from 'scheduled_session_v1'
    or v_catalog.currency is distinct from 'usd'
    or v_catalog.unit_amount is distinct from 7500
    or v_course.base_price * 100 is distinct from v_catalog.unit_amount::numeric
  then
    raise exception 'bls_renewal_canary_precondition_changed';
  end if;

  if v_session.external_class_id is not null
    and v_session.external_class_id is distinct from v_expected_external_id
  then
    raise exception 'bls_renewal_canary_identity_conflict';
  end if;

  if exists (
    select 1
    from public.class_sessions other
    where other.id <> v_session.id
      and other.external_class_id = v_expected_external_id
  ) then
    raise exception 'bls_renewal_canary_identity_duplicate';
  end if;

  update public.class_sessions
  set external_class_id = v_expected_external_id,
      updated_at = now()
  where id = v_session.id
    and external_class_id is null;

  -- Keep the customer path default-off in this migration.
  if (select active from public.landerware_registration_profiles
      where profile_key = v_profile.profile_key and version = v_profile.version)
  then
    raise exception 'bls_renewal_canary_activated_early';
  end if;
end
$canary$;

commit;
