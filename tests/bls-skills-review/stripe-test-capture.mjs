// Disposable Stripe test only. Never deploy as a site or let it see production keys.
import {createServer} from 'node:http';
import {createHmac,timingSafeEqual} from 'node:crypto';
import {writeFileSync} from 'node:fs';
const IDs=['c0ffee00-0000-4000-8000-000000000001','c0ffee00-0000-4000-8000-000000000002'];
const cmd=process.argv[2];
const port=45691;
if(cmd==='create'){
  const key=process.env.STRIPE_SECRET_KEY||'';
  if(!/^(?:sk_test_|rk_test_)/.test(key)) throw Error('Stripe test key required; live keys forbidden');
  for(const [index,id] of IDs.entries()){
    const form=new URLSearchParams({'mode':'payment','line_items[0][quantity]':'1',
     'line_items[0][price_data][currency]':'usd','line_items[0][price_data][unit_amount]':'5500',
     'line_items[0][price_data][product_data][name]':'Synthetic 910CPR BLS Skills Only test',
     'metadata[landerware_order_id]':id,'metadata[landerware_order_type]':'public',
     'metadata[bls_skills_isolated_test]':'yes','customer_email':`skills-proof-${index+1}@example.com`,
     'success_url':`http://127.0.0.1:${port}/done`,'cancel_url':`http://127.0.0.1:${port}/cancel`});
    const r=await fetch('https://api.stripe.com/v1/checkout/sessions',{method:'POST',headers:{Authorization:'Bearer '+key,
      'content-type':'application/x-www-form-urlencoded'},body:form,redirect:'error',signal:AbortSignal.timeout(15000)});
    const s=await r.json();
    if(!r.ok||s.livemode!==false||!s.id?.startsWith('cs_test_')||s.amount_total!==5500||s.currency!=='usd'||
       !s.url?.startsWith('https://checkout.stripe.com/'))throw Error('Stripe test checkout was not verified (HTTP '+r.status+')');
    console.log(id+' '+s.url);
  }
} else if(cmd==='listen'){
 const secret=process.env.STRIPE_WEBHOOK_TEST_SECRET||'',out=process.argv[3];
 if(!/^whsec_/.test(secret)||!out)throw Error('Stripe CLI test-listener secret and new private output file are required');
 const captured=new Map();
 createServer(async(req,res)=>{
   if(req.url==='/done'||req.url==='/cancel'){res.end('Test only. You can close this tab.');return;}
   if(req.method!=='POST'||req.url!=='/stripe'){res.writeHead(404).end();return;}
   try {
    const chunks=[];let bytes=0;
    for await(const chunk of req){bytes+=chunk.length;if(bytes>262144) throw Error('oversize');chunks.push(chunk);}
    const body=Buffer.concat(chunks),header=req.headers['stripe-signature'];
    const parts=String(header||'').split(',').map(x=>x.split('='));
    const stamp=parts.find(a=>a[0]==='t')?.[1];
    if(!/^\d+$/.test(stamp||'')||Math.abs(Date.now()/1000-Number(stamp))>300)throw Error('timestamp');
    const expected=createHmac('sha256',secret).update(stamp+'.').update(body).digest();
    if(!parts.some(([k,v])=>k==='v1'&&/^[a-f0-9]{64}$/.test(v||'')&&timingSafeEqual(expected,Buffer.from(v,'hex'))))throw Error('signature');
    const event=JSON.parse(body),s=event?.data?.object,id=s?.metadata?.landerware_order_id;
    if(event.type!=='checkout.session.completed'||!IDs.includes(id)||s?.metadata?.bls_skills_isolated_test!=='yes') {res.writeHead(204).end();return;}
    if(event.livemode!==false||s.livemode!==false||s.mode!=='payment'||s.payment_status!=='paid'||
       s.currency!=='usd'||s.amount_total!==5500||!s.id?.startsWith('cs_test_')||
       typeof s.payment_intent!=='string'||!s.payment_intent.startsWith('pi_')||typeof event.id!=='string')throw Error('unverified test evidence');
    if(captured.has(id)&&captured.get(id).id!==event.id)throw Error('different paid session for same fixture');
    captured.set(id,{id:event.id,type:event.type,livemode:false,data:{object:{
       id:s.id,mode:s.mode,payment_status:s.payment_status,amount_total:s.amount_total,currency:s.currency,
       metadata:{landerware_order_id:id,landerware_order_type:'public'},livemode:false,payment_intent:s.payment_intent
    }}});
    if(captured.size===2 && !captured.written){
      writeFileSync(out,JSON.stringify(IDs.map(id=>captured.get(id)),null,2),{mode:0o600,flag:'wx'});
      captured.written=true;
      console.log('Two signed Sandbox receipts verified; minimal capture written.');
    }
    res.writeHead(204).end();
   } catch {res.writeHead(400).end('Rejected test event');}
 }).listen(port,'127.0.0.1',()=>console.log('Listening on 127.0.0.1:'+port+'/stripe (signed synthetic Stripe test events only).'));
}else throw Error('Use create or listen <new private capture file>');
