
import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import {variants,approvedCatalog,normalizeOrder,stripeCheckoutBody,signedPayment} from '../supabase/functions/osha-outreach-checkout/domain.mjs';
const products=Object.entries(variants).map(([variant_key,v])=>({variant_key,hsi_sku:v.sku,unit_cents:v.hours===10?7000:15000,enabled:true}));
const buyer='a@example.test';
const id='11111111-1111-4111-8111-111111111111';
test('all eight official combinations route to one checkout and signed-in flow is not needed for course selection',()=>{
 assert.equal(Object.keys(variants).length,8);
 for(const [key,v] of Object.entries(variants)){
  const file='online-osha-'+v.hours+'-hour-'+v.sector+'-workplace-safety-outreach-training-course'+(v.language==='es'?'-spanish':'')+'.html';
  const html=readFileSync(new URL('../docs/'+file,import.meta.url),'utf8');
  assert.match(html,/noindex,follow/);
  const link=html.match(/href="(\/osha\/checkout\/\?course=[^"]+)"/)[1];
  assert.equal(new URL(link,'https://www.910cpr.com').searchParams.get('course'),key);
 }
});
test('strict catalog rejects disabled, mismatched or incomplete offers',()=>{
 assert.throws(()=>approvedCatalog(products.slice(1)),/catalog_unavailable/);
 assert.throws(()=>approvedCatalog([...products.slice(1),{...products[0],hsi_sku:'WRONG'}]),/catalog_unavailable/);
 assert.throws(()=>approvedCatalog([...products.slice(1),{...products[0],enabled:false}]),/catalog_unavailable/);
 assert.equal(approvedCatalog(products)['30:general-industry:es'].unitCents,15000);
});
test('mixed student variants price one Stripe session and ignore user-supplied SKU or unit price',()=>{
 const catalog=approvedCatalog(products);
 const students=[{first:' First ',last:'Student',email:buyer,variant:'10:construction:en',unit_cents:1},
  {first:'Second',last:'Student',email:'b@example.test',variant:'30:general-industry:es',sku:'wrong'}];
 const order=normalizeOrder({requestKey:id,students,expectedTotal:22000},catalog);
 assert.deepEqual(order.students[0],{first:'First',last:'Student',email:buyer,variant:'10:construction:en'});
 assert.equal(order.payerEmail,buyer);
 const p=stripeCheckoutBody({id,public_receipt:id,payer_email:buyer,
  students:order.students.map(s=>({...s,unit_cents:catalog[s.variant].unitCents}))},'https://www.910cpr.com');
 assert.equal(p.get('metadata[osha_order_id]'),id);
 assert.equal(p.get('line_items[0][price_data][unit_amount]'),'7000');
 assert.equal(p.get('line_items[1][price_data][unit_amount]'),'15000');
 assert.match(p.get('line_items[1][price_data][product_data][name]'),/General Industry \(Spanish\)/);
 assert.equal(p.get('mode'),'payment');
 assert.throws(()=>normalizeOrder({requestKey:id,students,expectedTotal:1},catalog),/price_changed/);
 assert.throws(()=>normalizeOrder({requestKey:id,students:[students[0],{...students[1],email:'A@example.test'}],expectedTotal:22000},catalog),/duplicate_student_email/);
});
test('verified event parsing requires a paid, exact-purpose Checkout Session in the right Stripe mode',()=>{
 const s={client_reference_id:id,id:'cs_test_abcdef',payment_status:'paid',livemode:false,mode:'payment',currency:'usd',
  amount_total:22000,payment_intent:'pi_123abc',metadata:{osha_order_id:id}};
 const event={type:'checkout.session.completed',id:'evt_123',livemode:false,data:{object:s}};
 assert.deepEqual(signedPayment(event,false),{orderId:id,sessionId:s.id,paymentIntent:s.payment_intent,amount:22000,eventId:'evt_123',live:false});
 assert.throws(()=>signedPayment(event,true),/invalid_payment/);
 assert.throws(()=>signedPayment({...event,data:{object:{...s,currency:'eur'}}},false),/invalid_payment/);
 assert.equal(signedPayment({...event,data:{object:{...s,payment_status:'unpaid'}}},false),null);
 assert.equal(signedPayment({...event,data:{object:{...s,metadata:{}}}},false),null);
});
