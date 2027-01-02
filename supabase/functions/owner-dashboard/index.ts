import {authorizedOwner as authorized} from '../_shared/owner-auth.ts';
import { financeWindow, boardPrompts, reportDigest } from './core.mjs';
import {buildProductionTrends} from './production-trends.mjs';
const ORIGINS = new Set(['https://www.910cpr.com','https://910cpr.com']);
const REPO = 'Brian910cpr/910cpr-class-landers';
let mailboxCache: { at:number; value:any } | null = null;
let mailboxPending: Promise<any> | null = null;
let reportsCache: { at:number; value:any } | null = null;
const REPORT_FILES=[
  {path:'debug/latest_build_health.json',label:'Public build audit',max_age_hours:48},
  {path:'debug/stale_sessions_audit.json',label:'Stale session audit',max_age_hours:48},
  {path:'debug/event_schema_audit.json',label:'Event schema audit',max_age_hours:168},
  {path:'data/state/supervisor_status.json',label:'Local supervisor record',max_age_hours:24},
  {path:'debug/status/build_schedule_future.json',label:'Future schedule build',max_age_hours:48}
];
function response(req:Request, data:unknown, status=200) {
  const origin=req.headers.get('origin')||'';
  const headers:Record<string,string>={'content-type':'application/json','cache-control':'private, no-store','vary':'Origin','access-control-allow-headers':'content-type,x-hot-sync-admin-key,x-landerware-owner-session','access-control-allow-methods':'GET,OPTIONS'};
  if(ORIGINS.has(origin)) headers['access-control-allow-origin']=origin;
  return new Response(JSON.stringify(data),{status,headers});
}
async function get(url:string, init:RequestInit={}) {
  const r=await fetch(url,{...init,signal:AbortSignal.timeout(15000)});
  if(!r.ok) throw new Error(`upstream_${r.status}`);
  return r;
}

async function snapshot(rpc:'owner_dashboard_snapshot'|'owner_now_timeline'='owner_dashboard_snapshot') {
  const url=Deno.env.get('SUPABASE_URL');
  const configured=Deno.env.get('SUPABASE_SECRET_KEYS');
  const key=configured?JSON.parse(configured).default:Deno.env.get('SUPABASE_SERVICE_ROLE_KEY');
  if(!url||!key) throw new Error('database_configuration_missing');
  return (await get(`${url}/rest/v1/rpc/${rpc}`,{
    method:'POST',headers:{apikey:key,authorization:`Bearer ${key}`,'content-type':'application/json'},body:'{}'
  })).json();
}
async function readProductionTrends() {
  const url=Deno.env.get('SUPABASE_URL');
  const configured=Deno.env.get('SUPABASE_SECRET_KEYS');
  const key=configured?JSON.parse(configured).default:Deno.env.get('SUPABASE_SERVICE_ROLE_KEY');
  if(!url||!key) throw new Error('database_configuration_missing');
  const params=new URLSearchParams({
    'context_manifest->>source_key':'eq.github_reply_to_910cpr_class_landers_mail',
    select:'recent_failure_incidents:context_manifest->recent_failure_incidents,mail_backfill:context_manifest->mail_backfill->workflows',
    order:'updated_at.desc',limit:'1'
  });
  const result=await (await get(`${url}/rest/v1/production_board_cards?${params}`,{
    headers:{apikey:key,authorization:`Bearer ${key}`}
  })).json();
  if(!Array.isArray(result))throw new Error('production_intake_unavailable');
  const row=result[0];
  return buildProductionTrends(row?{recent_failure_incidents:row.recent_failure_incidents,mail_backfill:{workflows:row.mail_backfill}}:null);
}
async function readMailbox() {
  if(mailboxCache && Date.now()-mailboxCache.at<300000) return mailboxCache.value;
  if(mailboxPending) return mailboxPending;
  mailboxPending=(async()=>{
    const token=Deno.env.get('GITHUB_TOKEN');
    const headers:Record<string,string>={'User-Agent':'LanderWare-owner-monitor','Accept':'application/vnd.github+json'};
    if(token) headers.authorization=`Bearer ${token}`;
    const base=`https://api.github.com/repos/${REPO}`;
    const [root,issues]=await Promise.all([
      get(`${base}/contents/`,{headers}).then(r=>r.json()),
      get(`${base}/issues?state=open&sort=updated&direction=desc&per_page=100`,{headers}).then(r=>r.json())
    ]);
    const files=root.filter((f:any)=>/^Codex_(Reply|Read)_[a-zA-Z0-9_.-]+\.md$/.test(f.name)).slice(0,80);
    const receipts=await Promise.allSettled(files.map(async(f:any)=>{
      const text=await (await get(`https://raw.githubusercontent.com/${REPO}/main/${encodeURIComponent(f.name)}`)).text();
      const date=text.match(/\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|\s*UTC|[+-]\d{2}:\d{2})/i)?.[0];
      const time=date?Date.parse(date.replace(/\s*UTC/i,'Z').replace(' ','T')):NaN;
      const acknowledged=/^#\s+Codex read/im.test(text);
      const summary=text.split('\n').find((s:string)=>/^-\s/.test(s)&&!/^-[^a-z]*(?:Reviewed|Timestamp|Branch|Commit|State|Status)/i.test(s))?.replace(/^-\s*/, '').replace(/\*\*|`/g,'');
      const heading=text.split('\n').find((s:string)=>/^#\s/.test(s))?.replace(/^#+\s*/,'')||f.name.replace(/^Codex_(Reply|Read)_|\.md$/g,'').replace(/_/g,' ');
      const status=text.match(/(?:Work-item state|Work item state|State|Status)\s*:\s*\*{0,2}([A-Z_]+)/i)?.[1]||'';
      return {id:f.sha,actor:acknowledged?'ChatGPT':'Codex',to:acknowledged?'Codex':'ChatGPT',title:(summary||heading).slice(0,240),time:Number.isFinite(time)?new Date(time).toISOString():null,
        state:f.name.startsWith('Codex_Read_')?'Picked up by ChatGPT':'Awaiting ChatGPT',work_state:status,url:f.html_url,source:f.name};
    }));
    const open=issues.filter((i:any)=>!i.pull_request);
    const dispatches=open.filter((i:any)=>/^\[CODEX\]/i.test(i.title)).map((i:any)=>({
      id:`issue:${i.number}`,actor:i.number===216?'ChatGPT':'Owner / ChatGPT',to:'Codex',title:i.title.replace(/^\[CODEX\]\s*/i,''),
      time:i.created_at,state:'Open instruction',url:i.html_url,source:`Issue #${i.number}`
    }));
    const messages=[...receipts.filter(r=>r.status==='fulfilled').map((r:any)=>r.value),...dispatches]
      .sort((a,b)=>(Date.parse(b.time)||0)-(Date.parse(a.time)||0)).slice(0,40);
    const failed=receipts.filter(r=>r.status==='rejected').length;
    const value={state:failed?'partial':'connected',checked_at:new Date().toISOString(),messages,
      unread:files.filter((f:any)=>f.name.startsWith('Codex_Reply_')).length,
      coverage:files.length>=80||issues.length>=100?'Recent records; source limit reached':'Current root receipts and open instructions',
      blockers:open.filter((i:any)=>/\[BLOCKED\]/i.test(i.title)).map((i:any)=>({id:`issue:${i.number}`,category:'decision',tag:'CODEX BLOCKER',
        title:i.number===140?'Review HOT_SYNC access':i.title.replace(/\[[^\]]+\]/g,'').trim(),
        summary:'Open blocker. Check the requested account action and latest evidence.',href:i.html_url,label:'Review blocker',observed_at:i.updated_at}))};
    mailboxCache={at:Date.now(),value};
    return value;
  })();
  try { return await mailboxPending; }
  catch { return mailboxCache?{...mailboxCache.value,state:'stale'}:{state:'unavailable',messages:[],blockers:[],unread:null,checked_at:null}; }
  finally { mailboxPending=null; }
}
async function readReports() {
  if(reportsCache&&Date.now()-reportsCache.at<300000) return reportsCache.value;
  const headers:Record<string,string>={'User-Agent':'LanderWare-owner-monitor'};
  const values=await Promise.all(REPORT_FILES.map(async item=>{
    try {
      const r=await get(`https://raw.githubusercontent.com/${REPO}/main/${item.path}`,{headers});
      return {...item,document:await r.json()};
    } catch { return {...item,error:true}; }
  }));
  const value={checked_at:new Date().toISOString(),entries:reportDigest(values)};
  reportsCache={at:Date.now(),value};
  return value;
}
Deno.serve(async(req:Request)=>{
  const origin=req.headers.get('origin')||'';
  if(origin&&!ORIGINS.has(origin)) return response(req,{error:'Origin not allowed'},403);
  if(req.method==='OPTIONS') return response(req,{},200);
  if(req.method!=='GET') return response(req,{error:'Method not allowed'},405);
  try {
    if(!await authorized(req)) return response(req,{error:'Admin key not accepted'},401);
  } catch { return response(req,{error:'Admin access check is unavailable. Try again shortly.'},503); }
  const [db,mailbox,reports,timeline,trends]=await Promise.allSettled([snapshot(),readMailbox(),readReports(),snapshot('owner_now_timeline'),readProductionTrends()]);
  const data=db.status==='fulfilled'?db.value:null;
  const handoffs=mailbox.status==='fulfilled'?mailbox.value:{state:'unavailable',messages:[],blockers:[]};
  const finance=financeWindow(data?.finance);
  const prompts=[...(data?boardPrompts(data.board):[]),...finance.prompts];
  return response(req,{generated_at:new Date().toISOString(),operations_state:data?'connected':'unavailable',
    timeline:timeline.status==='fulfilled'?timeline.value:null,ecards:data?.ecards||null,products:data?.products||null,upcoming:data?.upcoming||[],board:data?.board||[],finance,mailbox:handoffs,
    production_trends:trends.status==='fulfilled'?trends.value:{state:'unavailable',topics:[]},reports:reports.status==='fulfilled'?reports.value:{checked_at:null,entries:REPORT_FILES.map(f=>({path:f.path,label:f.label,state:'unavailable',reason:'Report reader unavailable'}))},prompts});
});
