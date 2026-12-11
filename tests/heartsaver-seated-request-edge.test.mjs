import assert from "node:assert/strict";
import test from "node:test";
import {mkdtemp,mkdir,readFile,writeFile,rm} from "node:fs/promises";
import {join} from "node:path";
import {tmpdir} from "node:os";
import {pathToFileURL} from "node:url";

test("private demand requires ordinary authorization and exact enabled preview scope",async()=>{
  const tmp=await mkdtemp(join(tmpdir(),"heartsaver-request-edge-"));
  const priorFetch=globalThis.fetch, priorDeno=globalThis.Deno;
  try {
    await mkdir(join(tmp,"edge")); await mkdir(join(tmp,"_shared"));
    const root=new URL("../supabase/functions/",import.meta.url);
    const e=await readFile(new URL("canonical-scheduling-demand/index.ts",root),"utf8");
    await writeFile(join(tmp,"edge/index.ts"),e.replace(/^import "jsr:[^\n]+\n/,""));
    for(const name of ["scheduling-clock.ts","external-roster-proof.ts","heartsaver-seated-request-preview.mjs"]){
      await writeFile(join(tmp,"_shared",name),await readFile(new URL("_shared/"+name,root),"utf8"));
    }
    const env={SUPABASE_URL:"https://example.test",SUPABASE_SERVICE_ROLE_KEY:"fixture",
      HEARTSAVER_SEATED_REQUEST_COURSE_UUID:"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
      HEARTSAVER_SEATED_REQUEST_LOCATION_UUID:"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"};
    globalThis.Deno={serve(){},env:{get:key=>env[key]}};
    const seen=[];
    globalThis.fetch=async (input,opts)=>{
      const url=new URL(input);
      seen.push(url);
      if(url.hostname==="schedule.910cpr.com"){
        return new Response(null,{status:opts.headers["x-hot-sync-admin-key"]==="fixture-admin"?204:401});
      }
      if(url.pathname.endsWith("/enrollware_reconciliation_health")) return Response.json({sessions:[]});
      return Response.json([]);
    };
    const {handleRequest}=await import(pathToFileURL(join(tmp,"edge/index.ts")).href);
    const start=new Date(Date.now()+86400000).toISOString().slice(0,10);
    const stop=new Date(Date.now()+3*86400000).toISOString().slice(0,10);
    const endpoint="https://example.test/functions/v1/canonical-scheduling-demand?from="+start+"&to="+stop;
    async function check(suffix,key="fixture-admin"){
      return handleRequest(new Request(endpoint+suffix,{headers:key?{"x-hot-sync-admin-key":key}:{}}));
    }
    for(const key of ["","wrong"]){
      assert.equal((await check("&heartsaver_request_preview=shipyard-v1",key)).status,401);
    }
    const candidates=()=>seen.filter(u=>u.pathname.endsWith("/class_sessions") && u.searchParams.get("select")?.includes("consumption_start_at"));
    assert.equal(candidates().length,0);
    const off=await check("&heartsaver_request_preview=shipyard-v1");
    assert.equal(off.status,200);
    assert.ok(!("seated_request_preview_profile" in await off.json()));
    assert.ok(!candidates().at(-1).searchParams.get("select").includes("max_students"));
    env.HEARTSAVER_SEATED_REQUEST_PREVIEW_ENABLED="true";
    for(const suffix of ["","&heartsaver_request_preview=other","&heartsaver_request_preview=shipyard-v1&heartsaver_request_preview=shipyard-v1"]){
      const v=await check(suffix); assert.equal(v.status,200);
      assert.ok(!("seated_request_preview_profile" in await v.json()));
    }
    const on=await check("&heartsaver_request_preview=shipyard-v1");
    assert.equal(on.status,200);
    assert.equal((await on.json()).seated_request_preview_profile,"heartsaver-shipyard-v1");
    const params=candidates().at(-1).searchParams;
    assert.equal(params.getAll("start_at").length,2);
    assert.match(params.getAll("start_at")[0],new RegExp("^gte\\."+start));
    assert.match(params.getAll("start_at")[1],new RegExp("^lt\\."+stop));
    const calls=params.get("select");
    assert.match(calls,/max_students/);
    assert.match(calls,/class_session_id_fkey\(id,course_id,starts_at,ends_at\)/);
    assert.doesNotMatch(calls,/public_notes|email|customer_id/);
    env.HEARTSAVER_SEATED_REQUEST_LOCATION_UUID="invalid";
    assert.ok(!("seated_request_preview_profile" in await (await check("&heartsaver_request_preview=shipyard-v1")).json()));
  } finally {globalThis.fetch=priorFetch;globalThis.Deno=priorDeno;await rm(tmp,{recursive:true,force:true});}
});
