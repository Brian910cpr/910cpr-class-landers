// Test only. Run the verified official Stripe CLI in a dedicated, sandbox-only
// profile. Never use --live or inherit API-key overrides.
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {isAbsolute} from 'node:path';
const run=promisify(execFile);
const cs=/^cs_test_[a-zA-Z0-9]+$/;
export function stripeTestCliProvider(binary,home,impl=run){
 if(typeof binary!=='string'||!isAbsolute(binary)||typeof home!=='string'||!isAbsolute(home))throw Error('missing_isolated_cli');
 const cli=async (op,args)=>{
   const env={...process.env,HOME:home,XDG_CONFIG_HOME:home+'/.config'};
   delete env.STRIPE_API_KEY;delete env.STRIPE_DEVICE_NAME;delete env.STRIPE_CLI_API_KEY;
   let result;
   try{
     const {stdout}=await impl(binary,['checkout','sessions',op,...args],{timeout:17000,env,maxBuffer:750000});
     result=JSON.parse(stdout);
   }catch{throw Error('sandbox_cli_request_failed');}
   if(result?.livemode!==false||!cs.test(result?.id||''))throw Error('sandbox_cli_result_rejected');
   return result;
 };
 const read=(op,id)=>{if(!cs.test(id))throw Error('sandbox_id_required');return cli(op,[id]).then(x=>{if(x.id!==id)throw Error('sandbox_id_mismatch');return x;});};
 return {
  mode:'test',retrieve:id=>read('retrieve',id),expire:id=>read('expire',id),
  create:(params,key)=>{
    if(!(params instanceof URLSearchParams)||typeof key!=='string'||!/^calendar-offer:[a-f0-9-]{36}$/.test(key))
      throw Error('invalid_sandbox_checkout_request');
    return cli('create',['--idempotency',key,...[...params].flatMap(([k,v])=>['-d',k+'='+v])]);
  }
 };
}
