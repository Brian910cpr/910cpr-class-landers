import test from 'node:test';
import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import {PassThrough} from 'node:stream';
import {runForwardedSandbox} from './run-forwarded-sandbox.mjs';

const env={LW_STRIPE_CLI_BINARY:'/fixture/stripe',LW_STRIPE_CLI_HOME:'/fixture/no-live-keys',
 LW_STRIPE_SANDBOX_ACCOUNT:'acct_Synthetic',LW_EXACT_V16_SOURCE:'/fixture/webhook.ts',
 LW_VERIFIED_FINALIZER_SQL:'/fixture/finalizer.sql',LW_STRIPE_TEST_URL_FILE:'/fixture/checkout.json',
 LW_STRIPE_FORWARD:'1',LW_STRIPE_FORWARD_PORT:'42731',STRIPE_API_KEY:'sk_live_MustNotRead',
 LW_REGISTER_SOURCE:'/fixture/register.html'};
const returned=data=>({stdout:JSON.stringify(data)});
const fixture=({live=false,account='acct_Synthetic',exit=0,dropListener=false,proof='pass',splitReady=false}={})=>{
 const steps=[];let listener;
 const execute=async (bin,args,o)=>{
   steps.push(args);
   assert.equal(o.env.HOME,env.LW_STRIPE_CLI_HOME);
   assert.ok(!Object.hasOwn(o.env,'STRIPE_API_KEY'));
   assert.match(o.env.NO_PROXY,/127\.0\.0\.1/);
   return returned(args[1]==='/v1/account'?{object:'account',id:account}:{object:'balance',livemode:live});
 };
 const launch=(bin,args,o)=>{
   steps.push(args);
   const child=new EventEmitter();
   child.exitCode=null;
   child.kill=()=>{child.exitCode=-18;steps.push('closed');};
   child.stdout=new PassThrough();
   child.stderr=new EventEmitter();
   if(bin===env.LW_STRIPE_CLI_BINARY){
     listener=child;
     assert.deepEqual(args,['listen','--events','checkout.session.completed,checkout.session.async_payment_succeeded',
        '--forward-to','http://127.0.0.1:42731/webhooks/stripe/test-offer']);
     assert.equal(o.env.LW_STRIPE_FORWARD_SECRET,undefined);
     queueMicrotask(()=>{
       if(!splitReady)child.stderr.emit('data','Ready! Your webhook signing secret is whsec_FixtureSigned_123456 (^C to quit)');
       else {
         child.stderr.emit('data','Ready! Your webhook signing secret is whsec_FixtureSigned_');
         child.stdout.write('separate stream\n');
         child.stderr.emit('data','123456 (^C to quit)');
       }
     });
   }else{
     assert.match(args.join(' '),/rehearse-installed-finalizer\.mjs$/);
     assert.ok(!args.join(' ').includes('whsec_'));
     assert.equal(o.env.LW_STRIPE_FORWARD_SECRET,'whsec_FixtureSigned_123456');
     assert.equal(o.env.LW_STRIPE_FORWARD_PORT,'42731');
     assert.equal(o.env.LW_REGISTER_SOURCE,env.LW_REGISTER_SOURCE);
     queueMicrotask(()=>{
       if(dropListener){
         listener.exitCode=1;
         listener.emit('exit',1);
       }else{
         const name='calendar publishes the same selectable Heartsaver offer to web and CSV, then accepts that ID into a hold and pays to a roster';
         child.stdout.end(proof==='pass'?'ok 1 - '+name+'\n':proof==='skip'?'ok 1 - '+name+' # SKIP no profile\n':'ok 1 - rehearse-installed-finalizer.mjs\n');
         child.exitCode=exit;
         child.emit('close',exit);
       }
     });
   }
   return child;
 };
 return {execute,launch,steps};
};

test('authorized Sandbox listener starts before roster runner and closes afterwards',async()=>{
 const f=fixture(); await runForwardedSandbox(env,f);
 assert.deepEqual(f.steps.slice(0,2),[['get','/v1/account'],['get','/v1/balance']]);
 assert.equal(f.steps.length,5);assert.equal(f.steps.at(-1),'closed');
});
test('wrong account or live balance cannot start a Stripe listener',async()=>{
 for(const opts of [{live:true},{account:'acct_Other'}]){
   const f=fixture(opts);await assert.rejects(runForwardedSandbox(env,f),{message:'sandbox_account_and_mode_not_verified'});
   assert.equal(f.steps.length,2);
 }
});
test('runner failure still stops the private listener',async()=>{
 const f=fixture({exit:1});await assert.rejects(runForwardedSandbox(env,f),/forwarded_sandbox_fixture_did_not_pass/);
 assert.equal(f.steps.at(-1),'closed');
});

test('a disconnected listener stops the running rehearsal without waiting for payment',async()=>{
 const f=fixture({dropListener:true});
 await assert.rejects(runForwardedSandbox(env,f),{message:'sandbox_listener_exited'});
 assert.deepEqual(f.steps.slice(-2),['closed','closed']);
});

for(const proof of ['unmatched','skip']) test(`exit zero with ${proof} does not prove a Stripe delivery`,async()=>{
 const f=fixture({proof});
 await assert.rejects(runForwardedSandbox(env,f),/named proof 0/);
 assert.equal(f.steps.at(-1),'closed');
});

test('without the rich registration page source the runner cannot contact Stripe',async()=>{
 for(const input of [undefined,'docs/register/index.html']){
   const f=fixture();
   await assert.rejects(runForwardedSandbox({...env,LW_REGISTER_SOURCE:input},f),
     {message:'explicit_sandbox_fixture_configuration_required'});
   assert.deepEqual(f.steps,[]);
 }
});

test('listener readiness waits for the complete secret on its own stream',async()=>{
 const f=fixture({splitReady:true});
 await runForwardedSandbox(env,f);
 assert.equal(f.steps.at(-1),'closed');
});
