const assert=require('node:assert/strict');
const {test}=require('node:test');
const fs=require('node:fs'),path=require('node:path');
const {pdf,terms,easternDate}=require('../docs/assets/group-quote-document.js');
test('print and downloadable quote terms agree with BLS and disclaim a hold',()=>{
  const html=fs.readFileSync(path.join(__dirname,'../docs/bls-group/index.html'),'utf8');
  const p=pdf(['AHA Heartsaver First Aid/CPR/AED (Basic)','Estimated total: $750.00']);
  for(const term of terms){
    assert.ok(html.includes(term),term);
    assert.ok(p.includes(term),term);
  }
  assert.match(p,/^%PDF-1\.4/);
  assert.match(p,/910CPR[\s\S]*Call 910-395-5193 and ask for Brian/);
  assert.match(p,/Pay\. Scheduling TBD\./);
  assert.match(p,/Estimated total: \$750\.00/);
  const xref=Number(p.match(/startxref\n(\d+)/)[1]);
  assert.equal(p.slice(xref,xref+4),'xref');
  assert.equal(easternDate(Date.parse('2026-11-30T01:00:00Z')),'Nov 29, 2026');
});
