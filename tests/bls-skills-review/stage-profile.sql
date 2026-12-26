-- Staging: add inactive BLS-only profile/context and keep existing bindings untouched.
BEGIN;
INSERT INTO public.landerware_registration_profiles
(profile_key,version,course_id,display_name,listed,registration_mode,session_policy,allowed_entry_contexts,
 required_fields,requirements,addons,payer_policy,pricing_behavior,corporate_context,confirmation_template_key,
 completion_prerequisites,active,form_schema)
SELECT 'native_bls_skills_only',1,course_id,'In-person Skills Session Only',false,registration_mode,session_policy,
 ARRAY['bls-skills']::text[],
 '["first_name","last_name","email","online_completed"]'::jsonb,'[]'::jsonb,'[]'::jsonb,
 '{"mode":"customer_pays"}'::jsonb,pricing_behavior,'{}'::jsonb,confirmation_template_key,
 completion_prerequisites,false,
 form_schema || jsonb_build_object(
  'description','AHA online course must already be completed; online course is not included.',
  'fields',(select jsonb_agg(case when f->>'key'='online_completed' then (f-'unless_choice')||'{"required":true}'::jsonb else f end order by idx)
            from jsonb_array_elements(form_schema->'fields') with ordinality as field(f,idx)
            where f->>'key' in ('first_name','last_name','email','online_completed')),
  'allowed_contexts','["bls-skills"]'::jsonb,'max_students',2,
  'default_choices','["skills_only"]'::jsonb,
  'option_groups','[{"key":"learning_path","label":"Course option","type":"radio","required":true,"price_mode":"course_total","choices":[{"key":"skills_only","label":"In-person Skills Session Only","catalog_keys":[],"bindings":{"learningPath":"skills-only"}}]}]'::jsonb,
  'driver_rules','[{"driver":"native_order"}]'::jsonb,
  'public_aliases','[{"public_course_id":"210549","context":"bls-skills","default_choices":["skills_only"],"title":"In-person Skills Session Only"}]'::jsonb,
  'back_url','/bls.html','back_urls','{"bls-skills":"/bls.html"}'::jsonb)
FROM public.landerware_registration_profiles
WHERE profile_key='native_skills_shared' AND version=2 AND NOT active AND course_id='skills-session-only'
ON CONFLICT(profile_key) DO NOTHING;
ALTER TABLE public.skills_session_context_config DROP CONSTRAINT skills_session_context_config_context_key_check;
ALTER TABLE public.skills_session_context_config ADD CONSTRAINT skills_session_context_config_context_key_check
CHECK(context_key IN ('cpr-aed','first-aid-cpr-aed','arc-blended','hsi-blended','bls-skills'));
INSERT INTO public.skills_session_context_config(context_key,course_id,qualification_course_id,enabled,capacity_policy_verified,policy_evidence)
SELECT 'bls-skills',id,id,false,true,'skills-session-policy.v1' FROM public.courses WHERE enrollware_course_id='509474'
ON CONFLICT(context_key) DO NOTHING;
COMMIT;
