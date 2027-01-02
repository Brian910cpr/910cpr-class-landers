// Only curated aggregates cross the owner dashboard's boundary, never raw intake mail.
const repo='Brian910cpr/910cpr-class-landers';
const day=86400000;
const key=(value)=>String(value||'').toLowerCase().replace(/[^a-z0-9]+/g,' ').trim();
const known={
  'verify public booking inventory':'Potential: an available class or its checkout link may not appear on the public schedule.',
  'admin refresh watcher':'Potential: staff may see stale availability and give customers out-of-date options.',
  'canonical session workspace reconciliation':'Potential: a booking may not appear consistently in the public schedule and staff roster.',
  'landerware anchor ci':'No direct customer impact shown by this check; a scheduling regression could escape review.',
  'legacy ical retrieval':'Potential: imported classes may be missing or stale where a schedule still depends on the legacy feed.'
};
const validDate=(value)=>typeof value==='string'&&Number.isFinite(Date.parse(value));
const count=(value)=>Number.isSafeInteger(value)&&value>0?value:0;
function sourceURL(value){
  if(typeof value!=='string')return null;
  try{
    const url=new URL(value);
    if(url.origin!=='https://github.com'||url.username||url.password)return null;
    const m=url.pathname.match(/^\/Brian910cpr\/910cpr-class-landers\/actions\/runs\/(\d+)(?:\/attempts\/(\d+))?\/?$/i);
    return m?'https://github.com/'+repo+'/actions/runs/'+m[1]+(m[2]?'/attempts/'+m[2]:''):null;
  }catch{return null}
}
const text=(value,max)=>typeof value==='string'?value.trim().slice(0,max):'';
export function buildProductionTrends(manifest,now=Date.now()){
  const raw=manifest?.recent_failure_incidents;
  if(!validDate(raw?.window_start)||!validDate(raw?.checked_at)||!Array.isArray(raw.workflows)
      ||Date.parse(raw.window_start)>Date.parse(raw.checked_at)||Date.parse(raw.checked_at)>now+300000)
    return {state:'unavailable',topics:[]};
  const historical=new Map();
  for(const record of (Array.isArray(manifest?.mail_backfill?.workflows)?manifest.mail_backfill.workflows:[])){
    const id=key(String(record?.workflow_result||'').split(' / ')[0]);
    if(id&&count(record?.message_count))historical.set(id,(historical.get(id)||0)+record.message_count);
  }
  const topics=new Map();
  for(const row of raw.workflows){
    const name=text(row?.workflow,150), id=key(name), n=count(row?.count);
    if(!id||!n||!validDate(row.last_failed_at)||Date.parse(row.last_failed_at)<Date.parse(raw.window_start)||Date.parse(row.last_failed_at)>Date.parse(raw.checked_at))continue;
    const impactStatus=['verified_limitation','risk','not_verified','no_direct_impact'].includes(row.ux_status)?row.ux_status:'not_verified';
    const entry={name,incidents:n,last_failed_at:row.last_failed_at,source_url:sourceURL(row.latest_run_url),
      ux_status:impactStatus,impact:text(row.ux_summary,280)||known[id]||'Customer impact has not been verified.',
      historical_mail_count:historical.get(id)||null};
    // The intake contract contains one row per workflow. Do not inflate counts if rows repeat.
    if(!topics.has(id)||n>topics.get(id).incidents)topics.set(id,entry);
  }
  return {state:now-Date.parse(raw.checked_at)>day?'stale':'ready', checked_at:raw.checked_at,
    window_start:raw.window_start,coverage:text(raw.coverage,200)||'Recorded GitHub failures only; coverage not specified.',
    topics:[...topics.values()].sort((a,b)=>b.incidents-a.incidents||Date.parse(b.last_failed_at)-Date.parse(a.last_failed_at)||a.name.localeCompare(b.name)).slice(0,5)};
}
