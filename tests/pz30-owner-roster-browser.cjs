'use strict';
// Local browser acceptance through the real All Classes page; only synthetic participants and auth.
const fs=require('node:fs'),http=require('node:http'),cp=require('node:child_process'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../docs');
const token='lw_s_'+'a'.repeat(64);
const a='10000000-0000-4000-8000-000000000001',b='10000000-0000-4000-8000-000000000002';
const rec=(id,label)=>({session_id:id,status:'completed',start_at:'2026-12-27T16:00:00Z',end_at:'2026-12-27T18:00:00Z',
  course_name:label,location_name:'Synthetic Room',source:'test',participant_count:1,registered_count:1,
  roster_available:true,count_available:true,registration_ids:['r-'+id],
  instructor_assignment:{state:'assigned',lead_name:'Synthetic Lead',assistants_state:'verified',assistants:[{name:'Synthetic Assistant',active:true}]},
  participants:[{registration_id:'r-'+id,customer_id:'p-'+id,registration_status:'active',display_name:'Synthetic Learner',email:'fixture@example.invalid'}]});
const outcomes=[rec(a,'Synthetic A'),rec(b,'Synthetic B')];
const before=`<script>
  localStorage.setItem('landerwareOwnerSession',JSON.stringify({token:${JSON.stringify(token)},expiresAt:new Date(Date.now()+30*86400000).toISOString()}));
  const nativeFetch=window.fetch.bind(window);window.mode='normal';window.dialogs=[];
  window.open=()=>({document:{write:html=>window.dialogs.push(html),close:()=>{}},focus:()=>{},print:()=>{}});
  window.fetch=(url,opts)=>{const u=new URL(url,location.href);if(u.pathname.endsWith('/canonical-session-workspace')){
    u.searchParams.set('fixture_mode',window.mode);return nativeFetch('/fixture'+u.search,opts);
  }throw Error('Unexpected outbound browser request');};
</script>`;
const after=`<script>(async()=>{
  const a=${JSON.stringify(a)},b=${JSON.stringify(b)};
  const $=id=>document.getElementById(id), use=id=>document.querySelector('[data-list-id="'+id+'"]').click();
  const wait=condition=>new Promise((resolve,reject)=>{let n=0;const tick=()=>condition()?resolve():++n>250?reject(Error('Timeout waiting for UI')):setTimeout(tick,25);tick()});
  const expect=(test,msg)=>{if(!test)throw Error(msg)};
  const output=()=>$('officialRoster').onclick();
  document.querySelector('[data-filter="all"]').click();
  await wait(()=>document.querySelector('[data-list-id="'+a+'"]'));
  mode='slow'; use(a); expect($('officialRoster').disabled,'Print enabled before exact detail'); output();
  expect(!dialogs.length,'Guard let loading print through');
  mode='stale'; use(b); await wait(()=>$('rosterNotice').textContent.includes('not been verified'));
  output(); expect($('officialRoster').disabled&&!dialogs.length,'Guard let stale print through');
  mode='wrong'; use(a); await wait(()=>$('rosterNotice').textContent.includes('did not match'));
  output(); expect($('officialRoster').disabled&&!dialogs.length,'Guard let cross-session print through');
  mode='normal'; use(b); await wait(()=>!$('officialRoster').disabled);
  expect($('classFacts').textContent.includes('Synthetic Lead')&&$('classFacts').textContent.includes('Synthetic Assistant'),'Missing canonical instructor detail');
  output();expect(dialogs.length===1&&dialogs[0].includes(b)&&!dialogs[0].includes(a)&&dialogs[0].includes('Synthetic Learner'),'Exact printable roster was not produced');
  mode='normal'; use(a); await wait(()=>!$('officialRoster').disabled);
  expect($('classFacts').textContent.includes('Participants1'),'Count was not rendered');
  document.body.dataset.pzResult='passed';
})().catch(e=>document.body.dataset.pzResult=e.message);</script>`;
const known=new Set(['/admin/all-classes.js','/admin/all-classes.css','/admin/canonical-session-model.js','/admin/admin-auth.js']);
const server=http.createServer((req,res)=>{
  const u=new URL(req.url,'http://127.0.0.1');
  if(u.pathname==='/admin/all-classes.html'){
    const page=fs.readFileSync(path.join(root,'admin/all-classes.html'),'utf8');
    res.setHeader('content-type','text/html; charset=utf-8');
    return res.end(page.replace('<head>','<head>'+before).replace('</body>',after+'</body>'));
  }
  if(u.pathname==='/fixture'){
    res.setHeader('content-type','application/json');
    if(req.headers['x-landerware-owner-session']!==token){res.statusCode=401;return res.end('{}')}
    const id=u.searchParams.get('session_id'),m=u.searchParams.get('fixture_mode');
    if(!id)return res.end(JSON.stringify({sessions:outcomes,generated_at:new Date().toISOString()}));
    const row=outcomes.find(s=>s.session_id===(m==='wrong'?b:id));
    const value=m==='stale'?{...row,count_available:false,roster_available:false,participant_count:null,participants:[],registration_ids:[]}:row;
    if(m==='slow')return setTimeout(()=>res.end(JSON.stringify({session:value,documents:[]})),250);
    return res.end(JSON.stringify({session:value,documents:[]}));
  }
  if(known.has(u.pathname)){res.setHeader('content-type',u.pathname.endsWith('.css')?'text/css':'application/javascript');return res.end(fs.readFileSync(path.join(root,u.pathname.slice(1)),'utf8'));}
  res.writeHead(404);res.end();
});
server.listen(0,'127.0.0.1',()=>{
  const local=fs.mkdtempSync(path.join(os.tmpdir(),'pz30-ui-'));
  const browser=process.env.CHROMIUM_BIN||'chromium';
  const child=cp.spawn(browser,['--headless','--no-sandbox','--disable-gpu','--no-first-run','--disable-background-networking',
    '--remote-debugging-port=0','--user-data-dir='+local,`http://127.0.0.1:${server.address().port}/admin/all-classes.html`],{stdio:['ignore','ignore','pipe']});
  const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  let errors='',finished=false;
  child.stderr.on('data',s=>errors=(errors+s).slice(-8000));
  child.on('error',e=>{if(!finished){finished=true;server.close();console.error(e.message);process.exitCode=1;}});
  (async()=>{
    let listener;
    for(let attempts=0;attempts<150;attempts++){
      listener=errors.match(/DevTools listening on (ws:\/\/[^\s]+)/)?.[1];
      if(listener)break;
      if(child.exitCode!==null)throw Error('Browser startup failed: '+child.exitCode);
      await pause(40);
    }
    assert.ok(listener,'Browser did not make a local test session available');
    const dbg=new URL(listener);
    let tab;
    for(let tries=0;!tab&&tries<80;tries++){
      const targets=await (await fetch('http://'+dbg.host+'/json/list')).json();
      tab=targets.find(x=>x.url.includes('/admin/all-classes.html'));
      if(!tab)await pause(50);
    }
    assert.ok(tab,'Test page was not opened');
    const ws=new WebSocket(tab.webSocketDebuggerUrl), pending=new Map();
    let id=0;
    await new Promise((resolve,reject)=>{ws.addEventListener('open',resolve,{once:true});ws.addEventListener('error',reject,{once:true});});
    ws.addEventListener('message',event=>{const data=JSON.parse(event.data);pending.get(data.id)?.(data);pending.delete(data.id);});
    const evaluate=expression=>new Promise(resolve=>{const request=++id; pending.set(request,resolve);ws.send(JSON.stringify({id:request,method:'Runtime.evaluate',params:{expression,returnByValue:true}}));});
    let label;
    for(let tries=0;tries<160;tries++){
      const value=await evaluate('document.body?.dataset?.pzResult ?? ""');
      label=value.result?.result?.value;
      if(label)break;
      await pause(50);
    }
    ws.close();
    assert.equal(label,'passed','Synthetic browser result: '+(label||'not reached'));
    console.log('Passed browser roster acceptance');
  })().catch(e=>{console.error(e.message);process.exitCode=1;}).finally(()=>{
    finished=true;child.kill();server.close();
  });
});
