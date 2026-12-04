import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import {createOfferPreviewSite} from './offer-123-preview-site.mjs';

const page=readFileSync(process.env.LW_REGISTER_SOURCE || new URL('../../../docs/register/index.html',import.meta.url),'utf8');
const module=readFileSync(new URL('./offer-123-preview.mjs',import.meta.url),'utf8');
const origin='http://127.0.0.1:42723';
const selection='/register/?session=lw-offer-v2-'+'a'.repeat(64);

test('real template is served only on isolated preview with locked same-origin resources',async()=>{
 const assets=[];
 const config={origin,registerSource:page,previewModule:module,readAsset:async path=>{assets.push(path);return 'fixture';},
  checkout:async()=>new Response('{}',{headers:{'set-cookie':'secret=discard','access-control-allow-origin':'*'}})};
 const handle=createOfferPreviewSite(config);
 assert.throws(()=>createOfferPreviewSite({...config,origin:'https://www.910cpr.com'}),/loopback/);
 const req=(path,init)=>handle(new Request(new URL(path,origin),init));
 const rendered=await req(selection); assert.equal(rendered.status,200);
 const html=await rendered.text();
 const nonce=html.match(/<script type="module" nonce="([^"]+)"/)?.[1];assert.ok(nonce);
 const policy=rendered.headers.get('content-security-policy');
 assert.ok(policy.includes("'nonce-"+nonce+"'"));assert.match(policy,/connect-src 'self'/);
 assert.match(rendered.headers.get('x-robots-tag'),/noindex/);
 assert.doesNotMatch(html,/googletagmanager|supabase\.co|analytics-attribution\.js/);
 assert.equal((await req('/register/?session=no-such-session')).status,404);
 assert.equal((await req('http://192.0.2.1:42723'+selection)).status,404);
 assert.equal((await req('/assets/site-theme.js')).status,404);
 assert.equal((await req('/register/offer-123-preview.mjs')).status,200);
 assert.deepEqual(assets,[]);
 assert.equal((await req('/assets/site-theme.css?v=sample')).status,200);
 assert.deepEqual(assets,['/assets/site-theme.css']);
 assert.equal((await req('/api/offer-checkout/',{method:'POST'})).status,403);
 const resp=await req('/api/offer-checkout/',{method:'POST',headers:{origin}});
 assert.equal(resp.status,200);assert.equal(resp.headers.get('set-cookie'),null);
 assert.equal(resp.headers.get('access-control-allow-origin'),null);
 const bad=createOfferPreviewSite({...config,checkout:async()=>Response.redirect('https://example.test/')});
 assert.equal((await bad(new Request(origin+'/api/offer-checkout/'))).status,502);
});
