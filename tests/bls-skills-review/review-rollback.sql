-- REVIEW ONLY. First disable Edge flag and revert public path (new checkouts).
-- Never invalidate a held/paid/unknown order, confirmation, or stored receipt.
BEGIN;
DO $preserve$
BEGIN
 IF EXISTS (SELECT 1 FROM public.landerware_public_orders WHERE course_id='509474')
 THEN RAISE EXCEPTION 'BLS Skills orders exist; leave immutable backing in place and keep feature flag off'; END IF;
 IF NOT EXISTS (SELECT 1 FROM public.courses WHERE enrollware_course_id='509474' AND registration_profile_key='native_bls_skills_only')
 THEN RAISE EXCEPTION 'Unexpected BLS Skills binding; rollback not applied'; END IF;
END $preserve$;
UPDATE public.skills_session_context_config SET enabled=false WHERE context_key='bls-skills';
UPDATE public.landerware_registration_catalog SET active=false WHERE course_id='509474';
UPDATE public.landerware_registration_profiles SET active=false WHERE profile_key='native_bls_skills_only';
UPDATE public.courses SET registration_profile_key='native_skills_shared' WHERE enrollware_course_id='509474';
COMMIT;
