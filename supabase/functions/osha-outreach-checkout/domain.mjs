
export const variants = Object.freeze(Object.fromEntries(
  [10,30].flatMap(hours=>['construction','general-industry'].flatMap(sector=>['en','es'].map(language=>{
    const key=[hours,sector,language].join(':');
    const sku='EC-OSHA'+hours+(sector==='construction'?'CON':'GEN')+(language==='es'?'SP':'');
    return [key,Object.freeze({hours,sector,language,sku,label:'OSHA '+hours+'-Hour '+(sector==='construction'?'Construction':'General Industry')+' ('+(language==='es'?'Spanish':'English')+')'})];
  }))),
));
export const uuid = s => typeof s==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(s);
export const centsOk = n => Number.isInteger(n)&&n>0&&n<=100000;
export function approvedCatalog(source){
 const map=Object.create(null);
 for(const row of source??[]){
  if(!Object.hasOwn(variants,row.variant_key)||!row.enabled||row.hsi_sku!==variants[row.variant_key].sku||!centsOk(row.unit_cents)||map[row.variant_key])throw Error('catalog_unavailable');
  map[row.variant_key]={...variants[row.variant_key],unitCents:row.unit_cents};
 }
 if(Object.keys(map).length!==8)throw Error('catalog_unavailable');
 return map;
}
export function normalizeOrder(body,catalog){
 if(!body||!uuid(body.requestKey)||!Array.isArray(body.students)||body.students.length<1||body.students.length>12)throw Error('invalid_order');
 const name=s=>typeof s==='string'&&s.trim().length<=100&&!/[\u0000-\u001f\u007f]/.test(s)?s.trim():'';
 const email=s=>typeof s==='string'&&s.trim().length<=254&&/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(s.trim())?s.trim().toLowerCase():'';
 const students=body.students.map(s=>{
  if(!s||!Object.hasOwn(catalog,s.variant))throw Error('invalid_variant');
  const first=name(s.first),last=name(s.last),address=email(s.email);
  if(!first||!last||!address)throw Error('invalid_student');
  return {first,last,email:address,variant:s.variant};
 });
 if(new Set(students.map(s=>s.email)).size!==students.length)throw Error('duplicate_student_email');
 const estimated=students.reduce((sum,s)=>sum+catalog[s.variant].unitCents,0);
 if(!Number.isInteger(body.expectedTotal)||body.expectedTotal!==estimated)throw Error('price_changed');
 const payerEmail=body.payerEmail?email(body.payerEmail):students[0].email;
 if(!payerEmail)throw Error('invalid_payer');
 return {requestKey:body.requestKey,payerEmail,students,expectedTotal:estimated};
}
export function stripeCheckoutBody(order,site){
 const p=new URLSearchParams({mode:'payment',customer_email:order.payer_email,client_reference_id:order.id,
 'metadata[osha_order_id]':order.id,'payment_method_types[0]':'card',
 success_url:site+'/osha/checkout/?receipt='+encodeURIComponent(order.public_receipt),
 cancel_url:site+'/osha/checkout/?receipt='+encodeURIComponent(order.public_receipt)+'&returned=1'});
 for(const [i,s] of order.students.entries()){
  p.set('line_items['+i+'][quantity]','1');
  p.set('line_items['+i+'][price_data][currency]','usd');
  p.set('line_items['+i+'][price_data][unit_amount]',String(s.unit_cents));
  p.set('line_items['+i+'][price_data][product_data][name]',variants[s.variant].label);
 }
 return p;
}
export function signedPayment(event,live){
 const s=event?.data?.object;
 if(!['checkout.session.completed','checkout.session.async_payment_succeeded'].includes(event?.type))return null;
 if(s?.metadata?.osha_order_id===undefined)return null;
 if(s.payment_status!=='paid')return null;
 if(event.livemode!==live||s.livemode!==live||s.mode!=='payment'||s.currency!=='usd'||
  !uuid(s.metadata.osha_order_id)||s.client_reference_id!==s.metadata.osha_order_id||
  typeof s.id!=='string'||!s.id.startsWith(live?'cs_live_':'cs_test_')||
  typeof s.payment_intent!=='string'||!/^pi_[A-Za-z0-9]+$/.test(s.payment_intent)||
  !Number.isInteger(s.amount_total)||s.amount_total<1||typeof event.id!=='string'||!/^evt_[A-Za-z0-9]+$/.test(event.id))throw Error('invalid_payment');
 return {orderId:s.metadata.osha_order_id,sessionId:s.id,paymentIntent:s.payment_intent,amount:s.amount_total,eventId:event.id,live};
}
