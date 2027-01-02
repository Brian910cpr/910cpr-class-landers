// Offline review fixture only. No database connection, migrations, or deployment.
// Input: nine isolated function bodies identified by proname; output: staged text only.
// Requires independent schema, lock, authority, room, and settlement tests before use.
// Never use a historical course number as an advanced session identity.
export const physicalNumberBody = `select case when c.course_key in ('aha-acls-provider-initial','aha-acls-provider-renewal','aha-pals-provider','aha-pals-provider-renewal') then
 (select p.course_number from public.native_advanced_course_policy p where p.course_id=c.id and p.profile_key=c.registration_profile_key and p.profile_key='native_advanced_'||p.course_number||'_draft'
 and p.course_number=case c.course_key when 'aha-acls-provider-initial' then '241108' when 'aha-acls-provider-renewal' then '209818' when 'aha-pals-provider' then '209805' when 'aha-pals-provider-renewal' then '251496' end)
 when c.enrollware_course_id not in ('241108','209818','209805','251496') then c.enrollware_course_id end from public.courses c where c.id=p_course_uuid`;

export const stageBodies = (defs)=>{if(defs.length!==9||new Set(defs.map(d=>d.proname)).size!==9)throw Error("expected nine distinct definitions");
const copy=Object.fromEntries(defs.map(d=>[d.proname,d.prosrc]));
function patch(name,a,b){if(copy[name].split(a).length!==2)throw Error('drift '+name);copy[name]=copy[name].replace(a,b)}
const physical='public.review_physical_number(c.id)';
patch('native_advanced_course_runtime_policy','c.enrollware_course_id=p.course_number',physical+'=p.course_number');
patch('native_checkout_bind_profile','native_checkout_profile(c.enrollware_course_id,p_context)','native_checkout_profile('+physical+',p_context)');
patch('native_checkout_create_order','select enrollware_course_id into v_course from public.courses where id=s.course_id;', 'select public.review_physical_number(s.course_id) into v_course;');
patch('native_checkout_receipt',"'orderId',o.id,'physicalCourseId',(select enrollware_course_id from public.courses where id=s.course_id)","'orderId',o.id,'physicalCourseId',case when o.registration_profile_snapshot->'profile'->>'profile_key' in ('native_advanced_241108_draft','native_advanced_209818_draft','native_advanced_209805_draft','native_advanced_251496_draft') then public.review_physical_number(s.course_id) else (select enrollware_course_id from public.courses where id=s.course_id) end");
patch('reserve_native_checkout_order','external_id,c.enrollware_course_id,lower','external_id,'+physical+',lower');
patch('native_checkout_profile','if c.id is null then select * into c from public.courses where enrollware_course_id=p_public_course_id; end if;',`if p_public_course_id in ('241108','209818','209805','251496') then
 if c.id is not null or p_context is distinct from '' then raise exception 'native_profile_not_configured'; end if;
 select x.* into strict c from public.courses x join public.native_advanced_course_policy pol on pol.course_id=x.id
 where pol.course_number=p_public_course_id and public.review_physical_number(x.id)=p_public_course_id and pol.enabled and pol.verified and pol.publication_enabled;
 elsif c.id is null then select * into c from public.courses where enrollware_course_id=p_public_course_id; end if;`);
patch('native_checkout_profile','course_id=c.enrollware_course_id and active','course_id='+physical+' and active');
patch('native_checkout_profile',"'physicalCourseId',c.enrollware_course_id","'physicalCourseId',"+physical);
patch('native_advanced_course_runtime_policy',"coalesce(q.expires_at,now()+interval '90 days')","q.expires_at");
patch('native_advanced_course_runtime_policy','(q.expires_at is null or q.expires_at>now())','q.expires_at is not null and q.expires_at>now()');
patch('native_advanced_course_runtime_policy','and c.max_students_default>=p.max_students','and c.base_price*100=p.session_cents and c.max_students_default>=p.max_students');
patch('reserve_native_checkout_order',"if o.id is not null or old_receipt.registration_id is not null then","if o.id is not null or old_receipt.registration_id is not null then\n  if (left(p_profile_key,16)='native_advanced_' or left(o.registration_profile_snapshot#>>'{profile,profile_key}',16)='native_advanced_')\n   and not ((o.id is not null and old_receipt.registration_id is null\n and o.registration_profile_snapshot->>'driver'='native_order'\n and o.registration_profile_snapshot#>>'{profile,profile_key}'=p_profile_key\n and o.registration_profile_snapshot#>>'{profile,version}'=p_version::text\n and o.registration_profile_snapshot#>>'{selection,externalId}'=p_external_id\n and p_external_id='lw-'||o.class_session_id::text\n and o.registration_profile_snapshot#>>'{selection,offerId}' is null\n and o.registration_profile_snapshot->>'context'='' and p_context=''\n and p_offer='{}'::jsonb and o.total=p_expected_total\n and o.registration_profile_snapshot->'inputs'=p_inputs) is true) then raise exception 'idempotency_conflict'; end if;");
patch('native_advanced_existing_session_ready','return coalesce(s.course_id=p.course_id',`return coalesce(exists(select 1 from public.resources room
 where room.id=s.resource_id and room.location_id=s.location_id and room.active
 and room.capacity>=p.max_students and room.name=p.resource_label and nullif(trim(p.resource_label),'') is not null)
 and s.course_id=p.course_id`);
patch('native_advanced_interval_ready','and s.max_students=4 and public.landerware_public_seat_state(s.id)',`and s.max_students=4
 and case when b.session_id=s.id and s.record_scope='operational' and s.registration_backend='landerware'
 then public.native_scheduling_seat_snapshot(s.id) @> '{"remaining":4,"capacity":4,"registered":0,"holds":0,"unreconciledReserved":0}'::jsonb
 else false end
 and public.landerware_public_seat_state(s.id)`);
patch('native_advanced_interval_ready',' return true;\nend',` return true;
exception when raise_exception then
 if sqlerrm in ('session_not_open','native_authority_identity_changed','native_authority_disabled','native_generated_authority_unavailable','native_generated_occupancy_unknown','unverified_capacity','native_occupancy_conflict') then return false; end if;
 raise;
end`);
patch('native_advanced_course_runtime_policy','ready:=p.enabled and p.verified',`ready:=p.enabled and p.verified and exists(select 1 from public.landerware_checkout_delivery_config cfg where cfg.id and cfg.enabled and cfg.provider='resend' and p.course_number=any(cfg.course_ids) and cfg.not_before<=now())`);
patch('native_checkout_claim_confirmation','and r.class_session_id=o.class_session_id',`and r.class_session_id=o.class_session_id
   and case when o.course_id in ('241108','209818','209805','251496')
     or exists(select 1 from public.native_advanced_offer_cohort ac where ac.session_id=s.id)
    then o.reconciliation_error is null and o.course_id=public.review_physical_number(s.course_id)
     and o.registration_profile_snapshot->>'physicalCourseId'=o.course_id
     and o.registration_profile_snapshot#>>'{selection,externalId}'=s.external_class_id
    else true end`);
return copy};
