/** Shared owner/runtime freshness contract. Database read time is not source time. */
export const ACTIVE_REGISTRATION_STATUSES = ['registered','confirmed','completed','active'] as const;
export const isActiveRegistration = (row: any) => ACTIVE_REGISTRATION_STATUSES.some(status => status === row?.status);

export function registrationProof(row: any, now = new Date(), options: {includeOwnerNativeProof?: boolean} = {}) {
  const active = Array.isArray(row.registrations)
    ? row.registrations.filter(isActiveRegistration) : [];
  // Native events use a local slug in this legacy column; the Enrollware
  // reconciliation contract accepts numeric external class IDs only.
  const localEvent = row.source === 'landerware_event' && !/^\d+$/.test(String(row.external_class_id || ''));
  const localOffer = row.source === 'landerware_public_offer' && /^lw-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(String(row.external_class_id || ''));
  // An accepted intake is owned by the canonical workspace. The legacy
  // registration backend still describes checkout, not roster ownership.
  // Require exact provenance; a synthetic-looking ID alone proves nothing.
  const evidence = row.external_session_evidence || {};
  const acceptedIntake = ['manual','gmail_registration_reconciliation'].includes(row.source)
    && evidence.source === 'gmail_registration_reconciliation'
    && evidence.verified_assignment === true
    && /^[0-9a-f]{16}$/.test(String(evidence.gmail_message_id || ''))
    && row.external_class_id === `lw-gmail:${evidence.gmail_message_id}`;
  const ownerReschedule = row.source === 'owner_confirmed_reschedule'
    && /^lw-owner-/.test(String(row.external_class_id || ''))
    && evidence.destination_is_native_landerware === true
    && evidence.workspace_link_basis === 'verified_owner_request_and_current_roster'
    && /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}/.test(String(evidence.owner_authorized_at || ''))
    && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(String(evidence.reconciles_workspace_id || ''));
  const poolEvent = row.source === '910cpr-2027-pool'
    && /^nseaswim-pool-(?:bls|family)-[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(String(row.external_class_id || ''));
  const native = acceptedIntake || (['landerware','manual'].includes(row.registration_backend) && (!row.external_class_id || localEvent || localOffer || (options.includeOwnerNativeProof === true && (ownerReschedule || poolEvent))));
  const proof = row.external_reconciliation || {};
  const observed = Date.parse(proof.source_observed_at || '');
  let status = 'external_reconciliation_required';
  if (!Array.isArray(row.registrations)) status = 'missing_registration_relationships';
  else if (native) status = 'current';
  else if (proof.complete === true && Number.isFinite(observed)) {
    const expected = proof.active_external_registration_ids;
    const sourceOwned = new Set(['enrollware','enrollware_history','enrollware_reconciled','gmail_enrollware','enrollware_owner_reconciliation']);
    const external = active.filter((r: any) => row.registration_backend === 'enrollware'
      || r.external_registration_id || sourceOwned.has(r.registration_source));
    const actual = external.map((r: any) => r.external_registration_id).sort();
    if (observed > now.getTime() + 300000 || now.getTime() - observed > 3600000) status = 'stale_reconciliation';
    else if (!Array.isArray(expected) || expected.length !== proof.active_registration_count
      || new Set(expected).size !== expected.length || actual.some((id: any) => !id)
      || JSON.stringify([...expected].sort()) !== JSON.stringify(actual)) status = 'registration_relationship_mismatch';
    else status = 'current';
  }
  return {count_available: status === 'current', demand_status: status,
    source_observed_at: native ? null : proof.source_observed_at || null,
    reconciled_at: native ? null : proof.reconciled_at || null,
    source_sha256: native ? null : proof.source_sha256 || null,
    freshness_minutes: native ? null : 60,
    active_registration_count: status === 'current' ? active.length : null};
}
