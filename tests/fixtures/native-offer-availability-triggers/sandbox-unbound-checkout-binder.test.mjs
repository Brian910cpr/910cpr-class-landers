import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';
import {recoverSandboxCheckoutBinding} from './recover-sandbox-checkout-binding.mjs';

test('fenced recovery binds only a unique verified test checkout to the expired protected hold',async()=>{
 const db=new PGlite();
 try{
 const at=new Date();
 const account='acct_Fixture';
 const order='ee88f143-7a29-4ceb-aa8d-3ba8db50fef9';
 const token='23b55501-eb5f-4f38-b730-ad341a230645';
 const file=async path=>readFile(new URL(path,import.meta.url),'utf8');
 await db.exec(`create role anon;create role authenticated;create role service_role;
 create schema lw_offer_events;
 create table lw_offer_events.publication(singleton bool primary key);
 insert into lw_offer_events.publication values(true);
 create table lw_offer_events.offer_hold(id uuid primary key,state text not null,expires_at timestamptz,
  checkout_create_started_at timestamptz,checkout_id text unique,payment_intent_id text);`);
 await db.exec(await file('sandbox-unbound-checkout-binder.sql'));
 const start=new Date(+at-1000000),expired=new Date(+at-100000);
 await db.query("insert into lw_offer_events.offer_hold values ($1,'held',$2,$3,null,null)",[order,expired,start]);
 const bind=async (token,checkoutId)=>(await db.query("select lw_offer_events.attach_recovered_sandbox_checkout($1,$2,$3) v",[order,token,checkoutId])).rows[0].v;
 await db.query("insert into lw_offer_events.sandbox_unbound_checkout_lease values ($1,$2,now()-interval '1 minute')",[order,token]);
 assert.equal(await bind(token,'cs_test_Existing'),null);
 await db.query("update lw_offer_events.sandbox_unbound_checkout_lease set lease_until=now()+interval '5 minutes'");
 assert.equal(await bind(order,'cs_test_Existing'),null);
 assert.equal(await bind(token,'cs_live_Unsafe'),null);
 const hold={id:order,account,claimToken:token,livemode:false,currency:'usd',amount:19000,status:'held',createStartedAt:start.toISOString(),holdExpiresAt:expired.toISOString()};
 const result=await recoverSandboxCheckoutBinding(hold,{account,now:+at,
  list:async()=>({object:'list',has_more:false,data:[{object:'checkout.session',id:'cs_test_Existing',mode:'payment',amount_total:19000,
   currency:'usd',livemode:false,created:Math.floor(+start/1000),status:'complete',payment_status:'paid',
   client_reference_id:order,payment_intent:'pi_Fixture',metadata:{landerware_order_id:order,landerware_offer_order_id:order}}]}),
  attachAndRead:async args=>bind(args.token,args.checkoutId)
 });
 assert.equal(result,'bound_for_reconciliation');
 assert.equal(await bind(token,'cs_test_Other'),null);
 assert.deepEqual(await bind(token,'cs_test_Existing'),{checkoutId:'cs_test_Existing',orderId:order});
 assert.deepEqual((await db.query('select state,payment_intent_id from lw_offer_events.offer_hold')).rows,[{state:'held',payment_intent_id:null}]);
 }finally{await db.close();}
});
