// Staging-only, read-only bindings. The caller owns the authenticated private
// connection; there is no DSN discovery, credential handling, or client SQL.
const snapshotSql='select lw_offer_events.read_scoped_offer_feed() as value';
const revisionSql='select lw_offer_events.read_scoped_offer_revision() as value';
const quoteSql='select lw_offer_events.lookup_published_offer_checkout($1) as value';
const offerPattern=/^lw-offer-v2-[0-9a-f]{64}$/;
const isObject=value=>value!==null&&typeof value==='object'&&!Array.isArray(value);

export function createScopedOfferSqlReadAdapter({query}={}){
 if(typeof query!=='function')throw Error('private_query_required');
 const read=async(sql,args=[])=>{
   const result=await query(sql,args);
   if(!Array.isArray(result?.rows)||result.rows.length!==1||!Object.hasOwn(result.rows[0]??{},'value'))
     throw Error('invalid_private_read_result');
   return result.rows[0].value;
 };
 return Object.freeze({
  readSnapshot:async()=>{
    const data=await read(snapshotSql);
    if(data!==null&&(!isObject(data)||!Array.isArray(data.offers)))throw Error('invalid_private_feed_snapshot');
    return data;
  },
  readCurrentRevision:async()=>{
    const value=await read(revisionSql);
    if(value!==null&&(!Number.isSafeInteger(value)||value<0))throw Error('invalid_private_feed_revision');
    return value; // null is never a substitute for the valid initial revision zero
  },
  lookupOffer:async offerId=>{
    if(typeof offerId!=='string'||!offerPattern.test(offerId))return null;
    const offer=await read(quoteSql,[offerId]);
    if(offer!==null&&(!isObject(offer)||offer.offerId!==offerId))throw Error('invalid_private_offer_lookup');
    return offer;
  }
 });
}
