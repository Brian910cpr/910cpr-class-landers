// Read-only source + disposable database suite. Real Stripe rehearsals are
// deliberately not discovered by this runner.
import {spawnSync} from 'node:child_process';
import {existsSync,readdirSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const directory=fileURLToPath(new URL('.',import.meta.url));
const register=fileURLToPath(new URL('../../../docs/register/index.html',import.meta.url));
if(!existsSync(register)) throw Error('Expected the checkout page from this same Git checkout');
const files=readdirSync(directory).filter(name=>name.endsWith('.test.mjs')).sort();
if(files.length<10) throw Error('Incomplete checkout test suite');
if(Number(process.versions.node.split('.')[0])<24) throw Error('Run this suite with Node 24 or newer');
const env={LW_REGISTER_SOURCE:register};
for(const key of ['PATH','Path','SystemRoot','WINDIR','TEMP','TMP','TMPDIR']) {
  if(process.env[key]) env[key]=process.env[key];
}
const start=performance.now();
const run=spawnSync(process.execPath,['--test',...files.map(name=>join(directory,name))],{
  cwd:directory,env,stdio:'inherit',timeout:120000,windowsHide:true
});
console.log('Checkout fixture runtime: '+((performance.now()-start)/1000).toFixed(1)+' s across '+files.length+' files. No hosted payment was attempted.');
if(run.error) throw run.error;
process.exitCode=run.status??1;
