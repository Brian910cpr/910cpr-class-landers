// Staging fixture only: run the Stripe CLI listener and disposable roster
// runner as children of this one process so they share a loopback namespace.
import {spawn,execFile} from 'node:child_process';
import {once} from 'node:events';
import {createInterface} from 'node:readline';
import {promisify} from 'node:util';
import {isAbsolute} from 'node:path';
import {pathToFileURL} from 'node:url';

const exec=promisify(execFile);
const validAccount=/^acct_[A-Za-z0-9]+$/;
const proofName='calendar publishes the same selectable Heartsaver offer to web and CSV, then accepts that ID into a hold and pays to a roster';
const fixture='rehearse-installed-finalizer.mjs';

export async function runForwardedSandbox(env=process.env,{execute=exec,launch=spawn}={}) {
 const binary=env.LW_STRIPE_CLI_BINARY,home=env.LW_STRIPE_CLI_HOME,account=env.LW_STRIPE_SANDBOX_ACCOUNT;
 const port=Number(env.LW_STRIPE_FORWARD_PORT||42723);
 const paths=[binary,home,env.LW_EXACT_V16_SOURCE,env.LW_VERIFIED_FINALIZER_SQL,
   env.LW_STRIPE_TEST_URL_FILE,env.LW_REGISTER_SOURCE];
 if(paths.some(s=>typeof s!=='string'||!isAbsolute(s))||!validAccount.test(account??'')||
    !Number.isSafeInteger(port)||port<1024||port>65535||env.LW_STRIPE_FORWARD!=='1')
   throw Error('explicit_sandbox_fixture_configuration_required');
 const cliEnv={PATH:env.PATH,HOME:home,XDG_CONFIG_HOME:home+'/.config',STRIPE_NO_AUTO_UPDATE:'1'};
 for(const key of ['HTTPS_PROXY','HTTP_PROXY','NO_PROXY','https_proxy','http_proxy','no_proxy','SSL_CERT_FILE','NODE_EXTRA_CA_CERTS'])
   if(typeof env[key]==='string'&&env[key])cliEnv[key]=env[key];
 cliEnv.NO_PROXY=[cliEnv.NO_PROXY,'127.0.0.1','localhost'].filter(Boolean).join(',');
 cliEnv.no_proxy=[cliEnv.no_proxy,'127.0.0.1','localhost'].filter(Boolean).join(',');
 const read=async args=>{
   try{return JSON.parse((await execute(binary,args,{env:cliEnv,timeout:18000,maxBuffer:300000})).stdout);}
   catch{throw Error('sandbox_account_read_failed');}
 };
 const stripeAccount=await read(['get','/v1/account']);
 const balance=await read(['get','/v1/balance']);
 if(stripeAccount?.object!=='account'||stripeAccount.id!==account||
   balance?.object!=='balance'||balance.livemode!==false)throw Error('sandbox_account_and_mode_not_verified');

 // No --live flag; dedicated approved test profile only. Never print the
 // listener output or supply a signing secret as a command-line argument.
 const listener=launch(binary,['listen','--events','checkout.session.completed,checkout.session.async_payment_succeeded',
   '--forward-to','http://127.0.0.1:'+port+'/webhooks/stripe/test-offer'],{env:cliEnv,stdio:['ignore','pipe','pipe']});
 let timer,child,completedEvents=0,deliveryAttempts=0;
 // A subprocess can disconnect after printing Ready. Stop immediately rather
 // than leave a stale hosted link waiting for a webhook that cannot arrive.
 const listenerEnded=new Promise(resolve=>{
   listener.once('error',()=>resolve('sandbox_listener_failed'));
   listener.once('exit',()=>resolve('sandbox_listener_exited'));
 });
 const whileListening=async operation=>{
   const result=await Promise.race([
     operation.then(value=>({value})),
     listenerEnded.then(message=>({message}))
   ]);
   if(result.message)throw Error(result.message);
   return result.value;
 };
 const tally=chunks=>{
   for(const line of chunks.toString().split('\n')){
     if(/-->\s+checkout\.session\.(?:completed|async_payment_succeeded)/.test(line))completedEvents++;
     if(/<--\s+\[\d{3}\]\s+POST.*127\.0\.0\.1/.test(line))deliveryAttempts++;
   }
 };
 listener.stdout.on('data',tally);listener.stderr.on('data',tally);
 try {
   const secret=await whileListening(new Promise((ok,fail)=>{
     const readStream=()=>{
       let observed='';
       return chunk=>{
         observed=(observed+chunk.toString()).slice(-8000);
         // An arbitrary stdout/stderr chunk ending inside the secret isn't readiness.
         const parsed=/webhook signing secret is\s+(whsec_[A-Za-z0-9_-]{12,120})(?=\s)/i.exec(observed);
         if(parsed)ok(parsed[1]);
       };
     };
     listener.stdout.on('data',readStream());listener.stderr.on('data',readStream());
     timer=setTimeout(()=>fail(Error('sandbox_listener_not_ready')),35000);
   }));
   clearTimeout(timer);
   const fixtureEnv={...cliEnv,LW_STRIPE_FORWARD:'1',LW_STRIPE_CLI_BINARY:binary,LW_STRIPE_CLI_HOME:home,
     LW_STRIPE_SANDBOX_ACCOUNT:account,LW_EXACT_V16_SOURCE:env.LW_EXACT_V16_SOURCE,
     LW_VERIFIED_FINALIZER_SQL:env.LW_VERIFIED_FINALIZER_SQL,LW_STRIPE_TEST_URL_FILE:env.LW_STRIPE_TEST_URL_FILE,
     LW_STRIPE_FORWARD_PORT:String(port),LW_STRIPE_FORWARD_SECRET:secret,
     LW_REGISTER_SOURCE:env.LW_REGISTER_SOURCE};
   child=launch(process.execPath,['--test','--test-reporter=tap','--test-name-pattern','^'+proofName+'$',fixture],
     {env:fixtureEnv,stdio:['ignore','pipe','inherit']});
   const proof=createInterface({input:child.stdout,crlfDelay:Infinity});
   let proofCount=0;
   proof.on('line',line=>{
     if(/^ok [0-9]+ - /.test(line)&&line.replace(/^ok [0-9]+ - /,'')===proofName)proofCount++;
   });
   try{
     // Exit 0 is insufficient: Node can succeed when the filter runs no tests.
     // Wait for close so the final TAP line is read before interpreting status.
     const [code]=await whileListening(once(child,'close'));
     if(code!==0||proofCount!==1)throw Error('forwarded_sandbox_fixture_did_not_pass (completion notices '+completedEvents+', loopback attempts '+deliveryAttempts+', named proof '+proofCount+')');
   }finally{proof.close();}
 } finally {
   clearTimeout(timer);
   if(child&&child.exitCode===null)child.kill();
   listener.kill();
 }
}

if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href){
 try{await runForwardedSandbox();}catch(e){console.error(e.message);process.exitCode=1;}
}
