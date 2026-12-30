-- Run only against the unactivated environment. Read-only SQL regression.
BEGIN READ ONLY;
DO $test$
DECLARE
  v_accepted boolean := false;
BEGIN
  IF EXISTS (
    SELECT 1 FROM public.skills_session_context_config
    WHERE context_key = 'bls-skills' AND enabled
  ) THEN RAISE EXCEPTION 'BLS Skills context must remain default-off'; END IF;

  IF public.skills_session_native_option('bls-skills', '{}'::jsonb)
     IS NOT NULL THEN
    RAISE EXCEPTION 'BLS Skills admitted without publisher proof';
  END IF;

  BEGIN
    SELECT coalesce(
      (public.native_checkout_profile('210549','bls-skills')->'profile'->>'active')::boolean,
      false)
    INTO v_accepted;
  EXCEPTION
    -- The inactive profile reader deliberately rejects the unavailable route.
    WHEN raise_exception THEN
      IF SQLERRM NOT IN ('invalid_context', 'course_not_available',
        'profile_not_available', 'checkout_profile_unavailable',
        'native_registration_unavailable', 'native_profile_not_configured') THEN RAISE; END IF;
  END;
  IF v_accepted THEN RAISE EXCEPTION 'BLS Skills profile must remain default-off'; END IF;
END
$test$;
ROLLBACK;