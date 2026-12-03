import { createHostedOfferCallback } from './hosted-offer-callback.mjs';

// Applied only to a copy of deployed Stripe webhook v16, after raw signature
// validation and before public/retail/skills lookup. Keep runtime untouched.
export const ROUTE_ANCHOR = '  const session=event?.data?.object||{};';
export const ROUTE_INSERT = '  const offerOutcome=await offerCallback(event);\n  if(offerOutcome)return reply(offerOutcome.body,offerOutcome.status);\n';
export function overlaySource(source) {
  const marker='  try{event=JSON.parse(raw)}catch{return reply({ok:false,error:"Invalid JSON"},400)}\n';
  if(source.split(ROUTE_ANCHOR).length!==2 || !source.includes(marker+ROUTE_ANCHOR) ||
     source.indexOf('await verify(raw,') > source.indexOf(marker) ||
     source.indexOf("db.from('landerware_public_orders')") < source.indexOf(ROUTE_ANCHOR))
    throw Error('deployed_webhook_shape_changed');
  return source.replace(ROUTE_ANCHOR,ROUTE_INSERT+ROUTE_ANCHOR);
}
export {createHostedOfferCallback};
