-- Reviewed additive RPC only. No profile or public data is activated here.
CREATE OR REPLACE FUNCTION public.bls_skills_seated_offer(p_start timestamptz)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path='' AS $$
DECLARE candidate record; result jsonb; existing integer; current_time timestamptz := statement_timestamp();
BEGIN
 IF p_start IS NULL OR p_start <= current_time OR p_start > current_time + interval '90 days' THEN RETURN NULL; END IF;
 SELECT count(*) INTO existing FROM public.class_sessions s
 JOIN public.courses c ON c.id=s.course_id JOIN public.locations l ON l.id=s.location_id
 JOIN public.people p ON p.id=s.lead_instructor_id
 WHERE c.enrollware_course_id='509474' AND s.start_at=p_start AND l.location_key='910cpr-office-shipyard'
 AND p.display_name='Brian Ennis' AND s.record_scope='operational' AND s.status IN ('scheduled','active');
 IF existing<>1 THEN RETURN NULL; END IF;
 SELECT s.id,s.external_class_id,s.external_session_evidence->'selectorOffer' AS original INTO candidate
 FROM public.class_sessions s JOIN public.courses c ON c.id=s.course_id
 JOIN public.locations l ON l.id=s.location_id JOIN public.people p ON p.id=s.lead_instructor_id
 WHERE c.enrollware_course_id='509474' AND s.start_at=p_start AND l.location_key='910cpr-office-shipyard'
 AND p.display_name='Brian Ennis' AND s.record_scope='operational' AND s.status IN ('scheduled','active')
 AND s.registration_backend='landerware' AND s.visibility='public' AND s.registration_status='open'
 AND s.max_students=2 AND s.price=55 AND s.end_at=p_start+interval '45 minutes'
 AND s.consumption_end_at=p_start+interval '60 minutes'
 AND s.external_session_evidence->>'materializedBy'='skills_session_native'
 AND s.external_session_evidence->'selectorOffer'->>'context'='bls-skills'
 AND s.external_session_evidence->'selectorOffer'->>'resource'=':: Wilmington; Shipyard Blvd - B'
 AND s.external_session_evidence->'selectorOffer'->>'checkoutProof'='bls-skills-room-b.v1'
 AND (SELECT count(*) FROM public.landerware_sessions w WHERE w.class_session_id=s.id)=1
 AND EXISTS (SELECT 1 FROM public.landerware_sessions w WHERE w.class_session_id=s.id
 AND w.external_session_id=s.external_class_id AND w.starts_at=s.start_at AND w.ends_at=s.end_at AND w.course_id=c.course_key)
 AND EXISTS (SELECT 1 FROM public.landerware_public_orders o WHERE o.class_session_id=s.id AND o.course_id='509474'
 AND o.status IN ('held','checkout_open','paid')
 AND o.registration_profile_snapshot->>'context'='bls-skills'
 AND o.registration_profile_snapshot->'profile'->>'profile_key'='native_bls_skills_only');
 IF NOT FOUND THEN RETURN NULL; END IF;
 result := candidate.original || jsonb_build_object('offerType','seated_class','sourceSessionId',candidate.id::text,
 'generatedAt',current_time,'validUntil',current_time + interval '5 minutes');
 -- Enforce independent qualification, closure, same session, priced inventory and occupied/held counts.
 IF public.skills_session_native_option('bls-skills',result) IS NULL THEN RETURN NULL; END IF;
 RETURN result;
END;
$$;
REVOKE ALL ON FUNCTION public.bls_skills_seated_offer(timestamptz) FROM public,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.bls_skills_seated_offer(timestamptz) TO service_role;

-- Public response shaping is done in Edge. This service-only read keeps the same
-- canonical per-slot authorization and five-minute freshness proof for each row.
CREATE OR REPLACE FUNCTION public.list_bls_skills_seated_offers()
RETURNS jsonb LANGUAGE sql STABLE SECURITY INVOKER SET search_path='' AS $$
 SELECT coalesce(jsonb_agg(o ORDER BY t.start_at) FILTER (WHERE o IS NOT NULL),'[]'::jsonb)
 FROM (
   SELECT DISTINCT s.start_at FROM public.class_sessions s JOIN public.courses c ON c.id=s.course_id
   WHERE c.enrollware_course_id='509474' AND s.start_at>statement_timestamp()
   AND s.start_at<=statement_timestamp()+interval '90 days' AND s.record_scope='operational'
   AND s.status IN ('scheduled','active') AND s.visibility='public' AND s.registration_status='open'
   AND s.external_session_evidence->>'materializedBy'='skills_session_native'
   AND s.external_session_evidence->'selectorOffer'->>'context'='bls-skills'
   AND s.external_session_evidence->'selectorOffer'->>'checkoutProof'='bls-skills-room-b.v1'
   ORDER BY s.start_at LIMIT 100
 ) t CROSS JOIN LATERAL (SELECT public.bls_skills_seated_offer(t.start_at) o) offer;
$$;
REVOKE ALL ON FUNCTION public.list_bls_skills_seated_offers() FROM public,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.list_bls_skills_seated_offers() TO service_role;
