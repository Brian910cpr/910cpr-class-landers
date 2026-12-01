const ORIGINS = new Set(["https://www.910cpr.com","https://910cpr.com"]);
const TABLE="transactional_email_outbox";
Deno.serve(async (req) => {
  const origin=req.headers.get("origin")||"";
  const headers={"Access-Control-Allow-Origin":ORIGINS.has(origin)?origin:"https://www.910cpr.com","Access-Control-Allow-Methods":"POST,OPTIONS","Access-Control-Allow-Headers":"apikey,authorization,content-type","Cache-Control":"no-store","Content-Type":"application/json",Vary:"Origin"};
  const reply=(body,status=200)=>new Response(JSON.stringify(body),{status,headers});
  if(!ORIGINS.has(origin))return reply({code:"forbidden"},403);
  if(req.method==="OPTIONS")return new Response(null,{status:204,headers});
  if(req.method!=="POST")return reply({code:"method"},405);
  try{
    const raw=await req.text(); if(raw.length>3000)return reply({code:"invalid"},400);
    let body;try{body=JSON.parse(raw)}catch{return reply({code:"invalid"},400)}
    if(!body||body.website||!Number.isInteger(body.count)||typeof body.requestId!=="string"||
      !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i.test(body.requestId)||
      typeof body.name!=="string"||typeof body.phone!=="string"||typeof body.email!=="string")
      return reply({code:"invalid"},400);
    const url=Deno.env.get("SUPABASE_URL"), key=Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
    if(!url||!key)return reply({code:"unavailable"},503);
    const ip=(req.headers.get("x-forwarded-for")||"unknown").split(",").at(-1)?.trim();
    const digest=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(key+":"+ip));
    const ipHash=Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,"0")).join("");
    const db=(path,opts={})=>fetch(url+"/rest/v1/"+path,{
      ...opts,signal:AbortSignal.timeout(8000),headers:{apikey:key,authorization:"Bearer "+key,"Content-Type":"application/json"}
    });
    const reservation=await db("rpc/cbpt_reserve_dec6",{method:"POST",body:JSON.stringify({p_request:body.requestId,p_name:body.name,p_phone:body.phone.replace(/\D/g,"").replace(/^1(?=\d{10}$)/,""),p_email:body.email,p_count:body.count,p_ip_hash:ipHash})});
    if(!reservation.ok)return reply({code:"unavailable"},503);
    const result=await reservation.json();
    if(result.code!=="ok")return reply({code:result.code},result.code==="invalid"?400:result.code==="rate"?429:409);
    let emailSent=false;
    try{
      const path=TABLE+"?idempotency_key=eq."+encodeURIComponent(result.emailKey);
      const [m]=await (await db(path+"&select=recipient_email,payload,status,attempt_count,created_at")).json();
      emailSent=m?.status==="sent";
      const mailKey=Deno.env.get("RESEND_API_KEY"),from=Deno.env.get("REQUIREMENT_FROM_EMAIL");
      if(m&&!emailSent&&mailKey&&from&&Date.now()-Date.parse(m.created_at)<23*3600000){
        const sent=await fetch("https://api.resend.com/emails",{method:"POST",signal:AbortSignal.timeout(6000),
          headers:{authorization:"Bearer "+mailKey,"Content-Type":"application/json","Idempotency-Key":result.emailKey},
          body:JSON.stringify({from,to:[m.recipient_email],reply_to:"brian@910cpr.com",subject:m.payload.subject,text:m.payload.text})});
        const receipt=await sent.json().catch(()=>({}));
        if(sent.ok&&receipt.id){
          emailSent=true;
          await db(path,{method:"PATCH",body:JSON.stringify({status:"sent",message_id:receipt.id,sent_at:new Date().toISOString()})});
        }
      }
    }catch{ /* Registered even if mail is pending. */ }
    return reply({code:"ok",emailSent});
  } catch {return reply({code:"unavailable"},503)}
});
