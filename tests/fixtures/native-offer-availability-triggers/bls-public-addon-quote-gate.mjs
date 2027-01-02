// Disposable fixture only. No deployment or payment wiring.
import {createHash} from 'node:crypto';

export function chooseQuoteOptions(offer, entries, state, revision) {
  if (!offer || offer.courseId !== '209806' || offer.currency !== 'usd' ||
      !Number.isSafeInteger(offer.baseCents) || offer.baseCents < 1 ||
      !Array.isArray(entries) || !(state instanceof Map) || typeof revision !== 'function')
    throw Error('catalog_unverified');
  const options = [], blocked = [], bindings = [], seen = new Set();
  for (const row of entries.filter(x=>x.active===true)) {
    if (!/^[a-z0-9_]+$/.test(row.key) || seen.has(row.key) ||
        !Number.isSafeInteger(row.unit_amount) || row.unit_amount<1 ||
        typeof row.display_name!=='string' || !row.display_name.trim()) throw Error('catalog_unverified');
    seen.add(row.key);
    const proof=state.get(row.key);
    if (!proof || typeof proof.available!=='boolean') throw Error('catalog_unverified');
    if (!proof.available) { blocked.push({key:row.key,reason:proof.reason}); continue; }
    if (typeof proof.product_id!=='string' || !proof.product_id ||
        !(proof.fulfillment_mode==='digital_code' && proof.inventory_required===true ||
          proof.fulfillment_mode==='manual' && proof.inventory_required===false)) throw Error('catalog_unverified');
    options.push({key:row.key,label:row.display_name,amountCents:row.unit_amount});
    bindings.push([row.key,proof.product_id,proof.fulfillment_mode,proof.inventory_required]);
  }
  options.sort((a,b)=>a.key.localeCompare(b.key));
  const opaqueRevision=revision(JSON.stringify([offer.offerId,offer.courseId,offer.baseCents,offer.currency,options,bindings.sort((a,b)=>a[0].localeCompare(b[0]))]));
  if (typeof opaqueRevision!=='string'||!/^[a-f0-9]{64}$/.test(opaqueRevision)) throw Error('catalog_unverified');
  return { publicQuote:{courseId:offer.courseId,baseCents:offer.baseCents,currency:offer.currency,options,revision:opaqueRevision}, privateBlocked:blocked };
}

// For an already verified server offer on the isolated preview only. The
// callback reads canonical products; do not connect it to shopper input.
export async function readBlsPreviewOptions(offer, readCatalog) {
  if (offer?.courseId!=='209806')
    return {status:'not_applicable',options:[]};
  if (typeof offer.offerId!=='string'||!offer.offerId ||
      typeof offer.publishVersion!=='string'||!offer.publishVersion ||
      typeof readCatalog!=='function')
    return {status:'temporarily_unavailable',options:[]};
  try {
    const snapshot = await readCatalog({
      offerId:offer.offerId, publishVersion:offer.publishVersion, courseId:offer.courseId,
    });
    if (!snapshot || snapshot.offerId!==offer.offerId ||
        snapshot.publishVersion!==offer.publishVersion || snapshot.courseId!==offer.courseId)
      return {status:'temporarily_unavailable',options:[]};
    const internalRevision = input => createHash('sha256')
      .update(JSON.stringify([offer.publishVersion,input])).digest('hex');
    const {publicQuote} = chooseQuoteOptions(offer,snapshot.entries,snapshot.state,internalRevision);
    return {status:'verified',options:publicQuote.options,revision:publicQuote.revision};
  } catch {
    // Optional add-ons are withheld. Do not substitute unverified prices or
    // make a verified base class unavailable because the optional read failed.
    return {status:'temporarily_unavailable',options:[]};
  }
}
