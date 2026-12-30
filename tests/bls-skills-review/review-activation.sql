-- REVIEW ONLY. Dedicated Edge feature flag must still be false before running.
BEGIN;
DO $gate$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM public.landerware_registration_profiles WHERE profile_key='native_bls_skills_only'
 AND version=1 AND NOT active AND NOT listed AND form_schema->'allowed_contexts'='["bls-skills"]'::jsonb
 AND form_schema->'public_aliases'->0->'default_choices'='["skills_only"]'::jsonb)
 OR NOT EXISTS (SELECT 1 FROM public.landerware_registration_profiles WHERE profile_key='native_skills_shared' AND version=2 AND NOT active)
 OR NOT EXISTS (SELECT 1 FROM public.landerware_registration_catalog WHERE course_id='509474' AND NOT active AND unit_amount=5500
 AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(addons) a WHERE coalesce((a->>'active')::boolean,false)))
 OR NOT EXISTS (SELECT 1 FROM public.courses WHERE enrollware_course_id='509474' AND registration_profile_key='native_skills_shared'
 AND base_price=55 AND duration_minutes=45 AND cleanup_buffer_minutes=15 AND max_students_default=2)
 OR NOT EXISTS (SELECT 1 FROM public.skills_session_context_config WHERE context_key='bls-skills' AND NOT enabled
 AND capacity_policy_verified AND policy_evidence='skills-session-policy.v1' AND course_id=qualification_course_id)
 OR EXISTS (SELECT 1 FROM public.landerware_public_orders WHERE course_id='509474')
 THEN RAISE EXCEPTION 'BLS-only activation preconditions changed'; END IF;
END $gate$;
UPDATE public.courses SET registration_profile_key='native_bls_skills_only' WHERE enrollware_course_id='509474';
UPDATE public.landerware_registration_profiles SET active=true WHERE profile_key='native_bls_skills_only';
UPDATE public.landerware_registration_catalog SET active=true WHERE course_id='509474';
UPDATE public.skills_session_context_config SET enabled=true WHERE context_key='bls-skills';
COMMIT;
