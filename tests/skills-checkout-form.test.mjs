import {legacySkillsReceipt} from '../docs/assets/checkout-receipt.js';
// Executes the actual shared form module in a minimal DOM, with no network/browser.
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import {conditionApplies,checkoutSelection,escapeCheckoutText} from '../supabase/functions/_shared/checkout-profile.mjs';
const source=readFileSync(new URL('../docs/assets/generic-checkout.js',import.meta.url),'utf8').replace(/^import .*;\r?\n/gm,'').replace('init();','globalThis.initialized=init();');
const key='11111111-1111-4111-8111-111111111111';
async function harness({online=false,uploads=false,file=null,failUpload=false,saved=false,paid=false,processing=false,refunded=false,legacy=null,legacySaved=false,manualFixture=null,requireConsent=false,betaFixture=false,bookProfile=null}={}){
 const calls=[],nodes=new Map(),store=new Map(),cards=[];let redirected,receipt;
 const profile={profileKey:bookProfile??(betaFixture?'native_bls_209806_v1':'generic'),profileVersion:1,title:betaFixture?'AHA BLS Provider - In-Person':'Fixture course',description:'Fixture description',fields:requireConsent?[{key:'current_bls_card_ack',type:'checkbox',label:'Bring your BLS card',required:true}]:[],baseCents:5500,maxStudents:2,backUrl:'/classes/',driverRules:[{driver:'native_order'}],defaultChoices:[online?'online':'skills'],optionGroups:[{key:'path',label:'Course option',type:'radio',required:true,choices:[{key:'skills',label:'Skills only',available:true,amountCents:0,catalog_keys:[]},{key:'online',label:'Online access + skills',available:true,amountCents:4000,catalog_keys:['code']}]}],uploads:uploads?[{key:'completion',label:'Certificate',mode:'optional',required:false,maxBytes:2097152,mimeTypes:['application/pdf']}]:[]};
 if(manualFixture){
  profile.optionGroups.push({key:'manual',label:'Course materials',type:'radio',required:true,choices:[
   {key:'customer_supplied_manual',label:'Bring the book',available:true,amountCents:0,catalog_keys:[],bindings:{manualChoice:'own-copy'}},
   {key:'buy_bls_2025_ebook',label:'Add the 2025 AHA BLS eBook to my order',amountCents:2000,catalog_keys:['aha_bls_provider_manual_ebook'],manufacturer_sku:'25-3102',bindings:{manualChoice:'ebook'},...manualFixture}
  ]});
 }
 function element(){return {hidden:false,disabled:false,required:false,textContent:'',value:'',files:[],dataset:{},events:{},setAttribute(key,value){this[key]=value;},addEventListener(key,handler){this.events[key]=handler;},focus(){},append(c){this.children=(this.children||[]).concat(c);},querySelectorAll(){return [];}};}
 for(const id of ['app','status','total','students','add-student','pay','check-status','checkout-form','result'])nodes.set(id,element());
 nodes.get('students').append=card=>cards.push(card);
 function card(){const c=element(),remove=element();c.choices=profile.optionGroups[0].choices.map(x=>({...element(),value:x.key,checked:profile.defaultChoices.includes(x.key)}));c.upload=Object.assign(element(),{dataset:{upload:'completion'},files:file?[file]:[]});
  c.billing=Object.assign(element(),{dataset:{field:'billingCode'},value:''});
  c.choices.forEach(el=>el.type='radio');
  c.ack=Object.assign(element(),{type:'checkbox',checked:false,dataset:{field:'current_bls_card_ack'}});
  c.ackWrapper=Object.assign(element(),{dataset:{configField:'current_bls_card_ack'},querySelector:()=>c.ack});
  c.wrapper=Object.assign(element(),{dataset:{uploadWrapper:'completion'},querySelector:()=>c.upload});
  const selectors={'.remove':remove};
  c.querySelector=s=>{
   if(!c.innerHTML?.match(new RegExp('class="[^\"]*\\b'+s.slice(1)+'\\b')))return null;
   return selectors[s]??=element();
  };
  c.querySelectorAll=s=>s==='[data-billing-field]'?[c.billing]:s==='[data-choice]:checked'?c.choices.filter(x=>x.checked):s==='[data-choice]'?c.choices:s==='[data-choice],.remove'?[...c.choices,remove]:s==='[data-upload]'?uploads?[c.upload]:[]:s==='[data-upload-wrapper]'?uploads?[c.wrapper]:[]:s==='[data-field]'?requireConsent?[c.ack]:[]:s==='[data-config-field]'?requireConsent?[c.ackWrapper]:[]:[];
  c.remove=()=>cards.splice(cards.indexOf(c),1);return c;}
 const query=new URLSearchParams(legacySaved?{course:'509474',skillsContext:'arc-blended',date:'2031-01-01',startTime:'09:00',instructor:'Fixture instructor',location:':: Wilmington; Shipyard Blvd'}:{session:'123456',paid:'1'}),selectionKey='native-checkout:'+JSON.stringify([...query].filter(([k])=>k!=='paid').sort(([a],[b])=>a.localeCompare(b)));
 if(legacySaved){store.set('skillsReservation:skills:'+encodeURIComponent(JSON.stringify(['509474','arc-blended','2031-01-01T09:00','Fixture instructor',':: Wilmington; Shipyard Blvd - B','old-block'])),key);receipt={status:'held',orderId:'order',amountCents:5500,students:[{selectedChoices:['skills'],uploads:{}}]};}
 if(saved){store.set(selectionKey,key);receipt={status:paid?'paid':refunded?'refunded':processing?'processing':'held',orderId:'order',amountCents:online?9500:5500,students:[{selectedChoices:[online?'online':'skills'],uploads:{}}]};}
 const model=()=>legacy?{ok:true,nativeReady:false,sessionId:'123456',fallbackRegistrationUrl:legacy}:({ok:true,profile,selection:{session:'123456'},session:{startsAt:'2031-01-01T14:00:00Z',location:betaFixture?':: Wilmington; Shipyard Blvd':'Fixture location'},...(receipt?{receipt}:{} )});
 const context=vm.createContext({legacySkillsReceipt,AbortSignal,URL,URLSearchParams,Intl,Date,Uint8Array,TextEncoder,TextDecoder,Error,Object,JSON,Number,String,console,conditionApplies,checkoutSelection,esc:escapeCheckoutText,btoa,
  location:{search:'?'+query,origin:'https://fixture.invalid',assign:url=>redirected=url},window:{},parent:{postMessage(){}},crypto:{randomUUID:()=>key},
  sessionStorage:{get length(){return store.size;},key:i=>[...store.keys()][i],getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,v)},ResizeObserver:class{observe(){}},
  document:{getElementById:id=>nodes.get(id),querySelectorAll:s=>s==='.student'?cards:[],documentElement:{scrollHeight:900,classList:{add(){}}},createElement:tag=>tag==='fieldset'?card():element()},
  fetch:async(url,init)=>{const action=new URL(url).pathname.split('/').at(-1);calls.push(action);const body=init.body?JSON.parse(init.body):null;
   if(action==='form'){if(legacySaved)assert.equal(init.headers['idempotency-key'],key,'resume the saved nonce before attempting a now-unavailable fresh offer');return Response.json(model());}
   if(action==='reserve'){assert.equal(body.profileKey,profile.profileKey);assert.equal(body.profileVersion,profile.profileVersion);assert.equal(store.get(selectionKey),key);receipt={status:'held',orderId:'order',amountCents:online?9500:5500,students:body.students.map(s=>({selectedChoices:s.selectedChoices,uploads:{}}))};return Response.json({ok:true,receipt});}
   if(action==='status')return Response.json({ok:true,receipt});
   if(action==='upload'&&failUpload)return Response.json({error:'document_storage_pending'},{status:503});
   if(action==='upload')return Response.json({ok:true,evidenceStatus:'received',approved:false});
   if(action==='checkout')return Response.json({ok:true,checkoutUrl:'https://checkout.stripe.com/c/pay/fixture'});
   throw Error('unexpected_action');}});
 vm.runInContext(source,context);await context.initialized;
 return {calls,nodes,store,cards,parseRoster:context.parseRoster,readRosterFile:context.readRosterFile,copy:(index,selector)=>context.copyOptions(cards[index],selector),submit:()=>context.submit({preventDefault(){}}),clearFile:()=>{file=null;for(const c of cards)c.upload.files=[];},redirected:()=>redirected};
}

test('shared form selects $55 skills or $95 online-inclusive options and proceeds with no certificate',async()=>{
 for(const online of [false,true]){const h=await harness({online,uploads:true});assert.match(h.nodes.get('total').textContent,online?/95/:/55/);await h.submit();assert.deepEqual(h.calls,['form','reserve','status','checkout']);assert.match(h.redirected(),/^https:\/\/checkout.stripe.com\//);}
});
test('collapsed students keep their required card acknowledgment and cannot reserve until complete',async()=>{
 const h=await harness({requireConsent:true});
 h.nodes.get('add-student').events.click({type:'click'});
 assert.equal(h.cards.length,2);
 assert.equal(h.cards[0].querySelector('.student-editor').hidden,true);
 assert.equal(h.cards[1].querySelector('.student-editor').hidden,false);
 assert.match(h.nodes.get('total').textContent,/110/);
 assert.ok(h.cards.every(c=>c.ack.required&&!c.ack.disabled));
 h.cards[1].ack.checked=true;
 await h.submit();
 assert.deepEqual(h.calls,['form']);
 h.cards[0].querySelector('.student-toggle').events.click();
 assert.equal(h.cards[0].querySelector('.student-editor').hidden,false);
 assert.equal(h.cards[1].querySelector('.student-editor').hidden,true);
 h.cards[0].ack.checked=true;
 await h.submit();
 assert.deepEqual(h.calls,['form','reserve','status','checkout']);
});
test('optional upload failure allows removing the file and retrying the saved hold without a duplicate reservation',async()=>{
 const file={type:'application/pdf',size:10,arrayBuffer:async()=>new TextEncoder().encode('%PDF-test').buffer};
 const h=await harness({uploads:true,file,failUpload:true});await h.submit();assert.equal(h.redirected(),undefined);assert.match(h.nodes.get('status').textContent,/not received/);assert.equal(h.nodes.get('pay').disabled,false);
 h.clearFile();await h.submit();assert.equal(h.calls.filter(x=>x==='reserve').length,1);assert.match(h.redirected(),/^https:\/\/checkout.stripe.com\//);
});
test('paid query alone does not confirm; a saved return uses server status and never reserves again',async()=>{
 const pending=await harness({saved:true});assert.equal(pending.nodes.get('checkout-form').hidden,false);await pending.submit();assert.equal(pending.calls.includes('reserve'),false);assert.match(pending.redirected(),/^https:\/\/checkout.stripe.com\//);
 const paid=await harness({saved:true,paid:true});assert.equal(paid.nodes.get('checkout-form').hidden,true);assert.match(paid.nodes.get('result').textContent,/Payment received/);assert.equal(paid.calls.includes('checkout'),false);
});
test('disabled upload configuration renders no upload control and the shared entry uses the configured form',async()=>{
 const h=await harness();assert.equal(h.cards[0].querySelectorAll('[data-upload]').length,0);
 const entry=readFileSync(new URL('../docs/register/checkout/index.html',import.meta.url),'utf8');assert.match(entry,/generic-checkout\.js\?v=[a-z0-9-]+/);assert.equal(entry.includes('<form'),false);
 const mirror=readFileSync(new URL('../docs/assets/checkout-profile.js',import.meta.url),'utf8'),server=readFileSync(new URL('../supabase/functions/_shared/checkout-profile.mjs',import.meta.url),'utf8');assert.equal(mirror,server);
});
test('saved observed payment hides the payment action and offers status recovery without confirming registration or charging again',async()=>{
 const h=await harness({saved:true,processing:true});assert.equal(h.nodes.get('pay').hidden,true);assert.match(h.nodes.get('status').textContent,/Payment received; registration confirmation is pending/);assert.doesNotMatch(h.nodes.get('result').textContent,/registration is confirmed/);
 await h.submit();assert.equal(h.calls.includes('reserve'),false);assert.equal(h.calls.includes('checkout'),false);assert.equal(h.redirected(),undefined);
});
test('saved refunded order shows its terminal state and cannot offer another payment or a confirmed registration',async()=>{
 const h=await harness({saved:true,refunded:true});assert.equal(h.nodes.get('pay').hidden,true);assert.match(h.nodes.get('status').textContent,/order was refunded/);assert.equal(h.nodes.get('result').textContent,'');
 await h.submit();assert.equal(h.calls.includes('checkout'),false);assert.equal(h.calls.includes('reserve'),false);
});
test('unconverted concrete classes expose the verified original route rather than a dead-end native form',async()=>{
 const url='https://coastalcprtraining.enrollware.com/enroll?id=123456',h=await harness({legacy:url});
 assert.deepEqual(h.calls,['form']);assert.equal(h.cards.length,0);assert.equal(h.nodes.get('app').children[0].href,url);assert.equal(h.nodes.get('app').children[0].target,'_top');
 const rejected=await harness({legacy:'https://unapproved.invalid/enroll?id=123456'});assert.equal(rejected.nodes.get('app').children[0].href,'/classes/');
});

test('legacy storage recovery uses only the matching receipt and rejects ambiguous saved reservations before a fresh claim',()=>{
 const selection={course:'509474',skillsContext:'arc-blended',date:'2031-01-01',startTime:'09:00',instructor:'Fixture instructor',location:':: Wilmington; Shipyard Blvd'};
 const identity=['509474','arc-blended','2031-01-01T09:00','Fixture instructor',':: Wilmington; Shipyard Blvd - B','fixture-block'];
 const name='skillsReservation:skills:'+encodeURIComponent(JSON.stringify(identity));
 let entries=[['unrelated-private-key','must-not-read'],[name,key]],reads=[];
 const storage={get length(){return entries.length;},key:i=>entries[i][0],getItem:n=>{reads.push(n);return entries.find(x=>x[0]===n)?.[1];}};
 assert.equal(legacySkillsReceipt(storage,selection),key);assert.deepEqual(reads,[name]);
 assert.equal(legacySkillsReceipt(storage,{...selection,skillsContext:'hsi-blended'}),'');
 entries.push(['skillsReservation:skills:'+encodeURIComponent(JSON.stringify([...identity.slice(0,5),'other-block'])),'22222222-2222-4222-8222-222222222222']);
 assert.throws(()=>legacySkillsReceipt(storage,selection),/ambiguous_saved_reservation/);
 entries=[[name,'not-a-receipt']];assert.equal(legacySkillsReceipt(storage,selection),'');
});

test('actual shared client resumes the old saved nonce before offer lookup and pays without a duplicate reservation',async()=>{
 const h=await harness({legacySaved:true});assert.equal(h.cards.length,1);await h.submit();assert.equal(h.calls.filter(x=>x==='form').length,1);assert.equal(h.calls.includes('reserve'),false);assert.match(h.redirected(),/^https:\/\/checkout.stripe.com\//);
});



test('course-matched official print and eBook links do not add a line item',async()=>{
 for(const key of ['native_bls_209806_v1','native_bls_359474_v1']){
  const h=await harness({betaFixture:true,bookProfile:key});
  assert.match(h.cards[0].innerHTML,/https:\/\/shopcpr\.heart\.org\/bls-provider-manual"/);
  assert.match(h.cards[0].innerHTML,/https:\/\/ebooks\.heart\.org\/product\/bls-provider-manual-ebook50210132"/);
  assert.ok(h.cards[0].innerHTML.indexOf('eBook from AHA')<h.cards[0].innerHTML.indexOf('Print book from AHA'));
  assert.match(h.cards[0].innerHTML,/Books aren’t added to your registration total/);
  assert.doesNotMatch(h.cards[0].innerHTML,/heartsaver-first-aid|DEMO-|invoice/i);
  assert.match(h.nodes.get('total').textContent,/55/);
  assert.match(h.nodes.get('app').innerHTML,/Wilmington, Shipyard Blvd/);
  assert.doesNotMatch(h.nodes.get('app').innerHTML,/:: Wilmington/);
  assert.deepEqual(h.calls,['form']);
 }
 const heartsaver=await harness({bookProfile:'native_heartsaver_209809_draft'});
 assert.match(heartsaver.cards[0].innerHTML,/https:\/\/shopcpr\.heart\.org\/heartsaver-first-aid-cpr-aed-student-workbook"/);
 assert.match(heartsaver.cards[0].innerHTML,/https:\/\/ebooks\.heart\.org\/product\/heartsaver%C2%AE-first-aid-cpr-aed-student-ebook50210194"/);
 assert.doesNotMatch(heartsaver.cards[0].innerHTML,/bls-provider-manual/);
 const other=await harness();assert.doesNotMatch(other.cards[0].innerHTML,/shopcpr/);
});
test('billing and add-ons copy independently and do not reserve anything',async()=>{
 const h=await harness({betaFixture:true});
 h.nodes.get('add-student').events.click({type:'click'});
 const [first,second]=h.cards;
 first.billing.value='Fixture payer';second.billing.value='Other payer';
 first.choices[0].checked=false;first.choices[1].checked=true;
 h.copy(0,'[data-billing-field]');
 assert.equal(second.billing.value,'Fixture payer');assert.equal(second.choices[1].checked,false);
 second.billing.value='Keep this code';
 h.copy(0,'[data-choice]');
 assert.equal(second.billing.value,'Keep this code');assert.equal(second.choices[1].checked,true);
 assert.deepEqual(h.calls,['form']);
});

test('roster copy/paste parses quoted CSV and spreadsheet rows without mapping billing data',async()=>{
 const h=await harness();
 const defs=[{key:'phone',required:true,label:'Phone',max_length:24}];
 const csv='First name,Last name,Email,Phone\r\n"Dee","Hall, Jr.",dee@example.test,910-555-0101';
 const row=h.parseRoster(csv,defs,[],2)[0];
 assert.equal(row.last_name,'Hall, Jr.');
 assert.equal(row.email,'dee@example.test');
 assert.deepEqual(Object.keys(row),['first_name','last_name','email','phone']);
 const rows=h.parseRoster('A\tOne\ta@example.test\nB\tTwo\tb@example.test',[],[],2);
 assert.equal(rows[1].first_name,'B');
 assert.deepEqual(h.calls,['form']);
});
test('roster rejects extra columns, invalid and duplicate emails, missing required phone, or capacity overflow',async()=>{
 const h=await harness(),p=h.parseRoster;
 assert.throws(()=>p('A,B,a@example.test,123,company-code',[],[],3),/student row/i);
 assert.throws(()=>p('A,B,not-an-email',[],[],3),/valid email/i);
 assert.throws(()=>p('A,B,a@example.test',[],['A@example.test'],3),/already on/);
 assert.throws(()=>p('A,B,a@example.test\nC,D,A@example.test',[],[],3),/already on/);
 assert.throws(()=>p('A,B,a@example.test',[{key:'phone',required:true,label:'Phone',max_length:24}],[],3),/Phone is required/);
 assert.throws(()=>p('A,B,a@example.test',[],[],0),/0 more students/);
 assert.throws(()=>p('A,"B,a@example.test',[],[],3),/not closed/);
 assert.deepEqual(h.calls,['form']);
});

test('file chooser reads only bounded UTF-8 CSV/TSV and sends no request before normal checkout',async()=>{
 const h=await harness(), read=h.readRosterFile, text='A\tB\ta@example.test';
 const file=(name,value)=>({name,size:value.length,arrayBuffer:async()=>value.buffer});
 const valid=file('roster.TSV',new TextEncoder().encode(text));
 assert.equal(await read(valid),text);
 assert.equal(h.parseRoster(await read(valid),[],[],1)[0].email,'a@example.test');
 await assert.rejects(read({...valid,name:'roster.pdf'}),/CSV or TSV/);
 await assert.rejects(read({...valid,size:128001,arrayBuffer:()=>{throw Error('must not read')}}),/128 KB/);
 await assert.rejects(read(file('large.csv',new TextEncoder().encode('A'.repeat(32001)))),/32,000/);
 await assert.rejects(read(file('bad.tsv',new Uint8Array([255]))),/UTF-8/);
 assert.deepEqual(h.calls,['form']);
});
test('course books retain official links and own-copy selection; only an available matched $20 eBook can appear',async()=>{
 const profile='native_bls_209806_v1';
 for(const options of [{available:false},{available:true,manufacturer_sku:'20-3102'},{available:true,catalog_keys:['unverified']}]){
  const h=await harness({bookProfile:profile,manualFixture:options});
  assert.match(h.cards[0].innerHTML,/I have my own copy/);
  assert.match(h.cards[0].innerHTML,/Print book from AHA/);
  assert.match(h.cards[0].innerHTML,/eBook from AHA/);
  assert.doesNotMatch(h.cards[0].innerHTML,/Add the 2025 AHA BLS eBook to my order/);
  assert.deepEqual(h.calls,['form']);
 }
 const stocked=await harness({bookProfile:profile,manualFixture:{available:true}});
 assert.match(stocked.cards[0].innerHTML,/Add the 2025 AHA BLS eBook to my order \(\+\$20\.00\)/);
 assert.match(stocked.cards[0].innerHTML,/I have my own copy/);
 assert.deepEqual(stocked.calls,['form']);
 const renewal=await harness({bookProfile:'native_bls_359474_v1'});
 assert.match(renewal.cards[0].innerHTML,/I have my own copy/);
 assert.match(renewal.cards[0].innerHTML,/I’ll get a copy directly from AHA/);
});