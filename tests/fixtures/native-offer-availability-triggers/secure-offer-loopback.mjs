// Isolated TLS socket for the test checkout. No public binding, credential
// discovery, certificate installation, or Stripe client. Requires an explicit
// certificate trusted by the test client; no certificate checks are skipped.
import {createServer} from 'node:https';
import {once} from 'node:events';
import {Readable} from 'node:stream';
const hostnamePattern=/^[a-z0-9][a-z0-9.-]{0,100}\.(test|invalid)$/;

export async function startSecureOfferLoopback({hostname,tls,makeHandler}={}){
 if(typeof hostname!=='string'||!hostnamePattern.test(hostname)||hostname.includes('..')||
    !tls?.key||!tls?.cert||typeof makeHandler!=='function')throw Error('explicit_private_tls_required');
 let origin,handler;
 const server=createServer({key:tls.key,cert:tls.cert,minVersion:'TLSv1.2'},async(req,res)=>{
  try {
   if(!origin||!handler||req.headers.host!==new URL(origin).host||
      !req.url?.startsWith('/')||req.url.startsWith('//')||req.url.includes('\\')){
    res.writeHead(404,{'cache-control':'no-store'}).end();return;
   }
   const method=req.method||'GET';
   if(!['GET','POST'].includes(method)){res.writeHead(405,{'cache-control':'no-store'}).end();return;}
   const url=new URL(req.url,origin);
   if(url.origin!==origin){res.writeHead(404,{'cache-control':'no-store'}).end();return;}
   const body=method==='POST'?{body:Readable.toWeb(req),duplex:'half'}:{};
   const response=await handler(new Request(url,{method,headers:req.headers,...body}));
   if(!(response instanceof Response))throw Error('unexpected_preview_response');
   const data=Buffer.from(await response.arrayBuffer());
   res.writeHead(response.status,Object.fromEntries(response.headers));res.end(data);
  }catch{if(!res.headersSent)res.writeHead(503,{'cache-control':'no-store'});res.end();}
 });
 server.requestTimeout=10000;
 server.headersTimeout=5000;
 let closed=false;
 const close=async()=>{
  if(closed)return;
  closed=true;server.closeAllConnections();
  await new Promise((resolve,reject)=>server.close(e=>e?reject(e):resolve()));
 };
 try{
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const address=server.address();
  if(!address||typeof address==='string'||address.address!=='127.0.0.1')throw Error('not_loopback');
  origin='https://'+hostname+':'+address.port;
  handler=makeHandler(origin);
  if(typeof handler!=='function')throw Error('invalid_preview_handler');
  return Object.freeze({origin,port:address.port,close});
 }catch(e){if(server.listening)await close();throw e;}
}
