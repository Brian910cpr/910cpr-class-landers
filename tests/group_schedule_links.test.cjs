const test=require('node:test'), assert=require('node:assert/strict'), fs=require('node:fs');
const {groupOffer}=require('../docs/assets/calendar-time-filters.js');
test('group links share a safe destination without changing an individual course selection',()=>{
  for(const f of ['bls','heartsaver','acls','pals']){
    assert.equal(groupOffer('/'+f).links[0].href,'/group-training.html?group='+f+'#request-form');
    assert.equal(groupOffer('/'+f+'.html').requestOnly,['acls','pals'].includes(f));
  }
  for(const f of ['arc','hsi']) assert.deepEqual(groupOffer('/'+f).links.map(x=>x.href),['bls','cpr'].map(c=>'/group-training.html?group='+f+'-'+c+'#request-form'));
  for(const p of ['/register/','/classes/','/bls/other','/arc/other'])assert.equal(groupOffer(p),null);
  assert.match(fs.readFileSync('docs/schedule.html','utf8'),/id="group"[\s\S]*?href="\/group-training.html#request-form"/);
});
