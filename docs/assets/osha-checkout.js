
const API='https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/osha-outreach-checkout';
const byId=id=>document.getElementById(id);
const form=byId('cart'),rows=byId('students'),notice=byId('notice'),params=new URLSearchParams(location.search);
const dollars=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
const messages={checkout_unavailable:'Online registration is not open right now. Please call 910CPR for current options.',
 invalid_student:'Check each participant’s name and email address.',
 duplicate_student_email:'Use a different email for each participant.',
 price_changed:'Pricing changed before payment. Reload to see current rates; you have not been charged.',
 invalid_payer:'Check the payment receipt email address.',
 order_expired:'This checkout link expired. Refresh and start a new order if payment was never completed.',
 idempotency_conflict:'This checkout was already started with different details. Restore the original participant details before retrying.'};
let catalog=new Map(), index=0, busy=false, receipt=params.get('receipt')||'',requestKey;
function msg(text){notice.textContent=text;}
async function api(route,body){
 const r=await fetch(API+'/'+route,{method:body?'POST':'GET',headers:body?{'Content-Type':'application/json'}:{},
   ...(body?{body:JSON.stringify(body)}:{}),cache:'no-store',referrerPolicy:'no-referrer',signal:AbortSignal.timeout(20000)});
 const p=await r.json();if(!r.ok)throw Error(p.error||'service_unavailable');return p;
}
function field(label,type,autocomplete){
 const wrapper=document.createElement('label'),input=document.createElement('input');wrapper.textContent=label;
 input.type=type;input.required=true;input.maxLength=type==='email'?254:100;input.autocomplete=autocomplete;wrapper.append(input);return wrapper;
}
function choice(label,key,choices){
 const wrapper=document.createElement('label'),input=document.createElement('select');wrapper.textContent=label;input.dataset.dimension=key;
 for(const [value,text] of choices){const o=document.createElement('option');o.value=value;o.textContent=text;input.append(o);}wrapper.append(input);return wrapper;
}
const inputs=card=>[...card.querySelectorAll('input')];
const dims=card=>[...card.querySelectorAll('select')];
const variant=card=>dims(card).map(el=>el.value).join(':');
const cards=()=>[...rows.children];
function total(){return cards().reduce((n,c)=>n+(catalog.get(variant(c))?.unitCents||0),0);}
function update(){
 byId('total').textContent='Order total: '+dollars.format(total()/100);
 byId('add').disabled=cards().length>=12;
 byId('copy').hidden=cards().length<2;
 cards().forEach((card,i)=>{card.querySelector('legend').textContent='Participant '+(i+1);card.querySelector('button').hidden=cards().length===1;});
}
function add(key,focus=false){
 if(busy||cards().length>=12)return;
 const id=++index,card=document.createElement('fieldset'),legend=document.createElement('legend'),wrap=document.createElement('div');
 wrap.className='row';
 wrap.append(field('First name','text','section-osha'+id+' given-name'),field('Last name','text','section-osha'+id+' family-name'),field('Email','email','section-osha'+id+' email'),
  choice('Hours','hours',[['10','10 hours'],['30','30 hours']]),choice('Industry','sector',[['construction','Construction'],['general-industry','General Industry']]),
  choice('Language','language',[['en','English'],['es','Spanish']]));
 const remove=document.createElement('button');remove.type='button';remove.textContent='Remove participant';
 remove.addEventListener('click',()=>{if(!busy&&cards().length>1){card.remove();update();byId('add').focus();}});
 card.append(legend,wrap,remove);rows.append(card);
 dims(card).forEach((el,i)=>{el.value=key.split(':')[i];});
 card.addEventListener('change',update);update();if(focus)inputs(card)[0].focus();
}
async function status(){
 if(!receipt)return;
 byId('status').disabled=true;
 try{
  const p=await api('status?receipt='+encodeURIComponent(receipt));
  msg(p.status==='paid'?'Payment received. 910CPR will process the enrollment and email each participant separately. Course access isn’t instant.':
   'Payment has not been confirmed on this page. If you paid, check again before starting another order.');
  byId('status').hidden=p.status==='paid';
 }catch{msg('Payment status is unavailable. If you paid, contact 910CPR before paying again.');}
 finally{byId('status').disabled=false;}
}
form.addEventListener('submit',async event=>{
 event.preventDefault();if(busy)return;busy=true;byId('pay').disabled=true;msg('Opening Stripe secure payment…');
 const students=cards().map(card=>{const [first,last,email]=inputs(card).map(i=>i.value);return {first,last,email,variant:variant(card)};});
 try{
  requestKey||=crypto.randomUUID();
  const p=await api('start',{requestKey,students,payerEmail:byId('payer').value,expectedTotal:total()});
  receipt=p.receipt;
  if(p.checkoutUrl){
   const u=new URL(p.checkoutUrl);if(u.origin!=='https://checkout.stripe.com')throw Error('service_unavailable');
   location.assign(u.href);return;
  }
  form.hidden=true;byId('status').hidden=false;await status();
 }catch(e){msg(messages[e.message]||'Checkout is unavailable. Retry here without changing details, or contact 910CPR.');}
 finally{busy=false;byId('pay').disabled=false;}
});
byId('add').addEventListener('click',()=>add(variant(cards()[0]),true));
byId('copy').addEventListener('click',()=>{if(!busy){const selected=variant(cards()[0]).split(':');for(const card of cards().slice(1))dims(card).forEach((el,i)=>{el.value=selected[i];});update();}});
byId('status').addEventListener('click',status);
if(receipt){byId('status').hidden=false;void status();}
else try{
 const {products}=await api('catalog');
 catalog=new Map(products.map(p=>[p.id,p]));
 if(catalog.size!==8)throw Error('checkout_unavailable');
 const selected=params.get('course');
 add(catalog.has(selected)?selected:'10:construction:en');
 form.hidden=false;msg('');
}catch(e){msg(messages[e.message]||messages.checkout_unavailable);}
