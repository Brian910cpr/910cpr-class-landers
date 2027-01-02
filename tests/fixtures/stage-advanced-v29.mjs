// Offline only: apply to a freshly verified public-registration v29 source copy.
// Never replace deployed source with the older repository entrypoint.
export function stageScheduledIdentity(source,version){
 if(version!==29)throw Error('recheck deployed version');
 const once=(from,to)=>{
  if(source.split(from).length!==2)throw Error('entrypoint drift: '+from);
  source=source.replace(from,()=>to);
 };
 once('import {genericCheckout,','import {physicalCourse,advancedMarker,genericCheckout,');
 once('courses(enrollware_course_id,name),','courses(enrollware_course_id,name,course_key),');
 once('const n=native[0];if(newRegistration)', 'const n=native[0];const currentCourse=await physicalCourse(n,id,Deno.env.get("ENABLE_ADVANCED_SCHEDULED")==="true",rpc);if(newRegistration)');
 once('course_id:n.courses.enrollware_course_id,','course_id:currentCourse,');
 once('\n const r=await fetch(`${ORIGIN}/data/schedule_future.json`','\n if(native.some((row:any)=>advancedMarker(row.courses)))throw Error("session_not_open");\n const r=await fetch(`${ORIGIN}/data/schedule_future.json`');
 const begin=source.indexOf("async function scheduleSession("), end=source.indexOf("async function catalog(",begin);
 if(begin<0||end<=begin)throw Error("missing schedule boundary");
 const prefix=source.slice(0,begin),suffix=source.slice(end);
 source=source.slice(begin,end);
 once('if(!s)throw Error("session_not_open");if(newRegistration)','if(!s||advancedMarker(s))throw Error("session_not_open");if(newRegistration)');
 source=prefix+source+suffix;
 once('if(!s)throw Error("session_not_open");if(newRegistration)','if(!s||(newRegistration&&advancedMarker(s)))throw Error("session_not_open");if(newRegistration)');
 once('genericCheckout({rpc,catalog,scheduleSession,fallbackUrl','genericCheckout({rpc,catalog,scheduleSession,advancedScheduledEnabled:()=>Deno.env.get("ENABLE_ADVANCED_SCHEDULED")==="true",fallbackUrl');
 return source;
}
export function stageGenericExports(source){
 if(!source.includes('async function physicalCourse(')||!source.includes('function advancedMarker(')||source.includes('export {physicalCourse'))throw Error('generic drift');
 return source+'\nexport {physicalCourse,advancedMarker};\n';
}
