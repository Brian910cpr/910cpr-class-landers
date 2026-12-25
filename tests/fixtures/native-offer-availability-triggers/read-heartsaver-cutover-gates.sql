-- Read-only operator check for the exact Heartsaver pilot. No customer data.
-- Installed objects and candidate resources are necessary, not sufficient.
-- Independently verify the exact reviewed room, instructor coverage, and
-- successful Sandbox payment with committed seats before any enablement.
with pilot_location as (
  select id,public from public.locations where location_key='910cpr-office-shipyard'
), pilot_course as (
  select id from public.courses
   where id='23dfcfa7-4224-46ed-8d45-64d43d5425db' and enrollware_course_id='209809'
)
select (select count(*) from pilot_location) exact_location_count,
 (select bool_or(public) from pilot_location) location_marked_public,
 (select count(*) from pilot_course) exact_course_count,
 (select count(*) from public.resources r join pilot_location x on x.id=r.location_id where r.active is true) exact_location_active_resources,
 to_regclass('lw_offer_events.publication') is not null as publication_installed,
 to_regclass('lw_offer_events.heartsaver_pilot_room_binding') is not null as physical_room_review_installed,
 to_regclass('public.native_heartsaver_full_course_policy') is not null as authorized_profile_installed,
 to_regprocedure('lw_offer_events.read_scoped_offer_feed()') is not null as feed_reader_installed,
 to_regprocedure('lw_offer_events.lookup_published_offer_checkout(text)') is not null as checkout_lookup_installed,
 to_regprocedure('public.native_checkout_finalize_order(uuid,text,jsonb)') is not null as shared_finalizer_installed;
