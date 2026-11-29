import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import vm from 'node:vm';

const html = readFileSync(new URL('../docs/bls-group/index.html', import.meta.url), 'utf8');
const js = html.match(/<script>([\s\S]*?)<\/script>/)[1];
function calculator() {
  const nodes = Object.fromEntries([...html.matchAll(/ id="([^"]+)"/g)].map(([,id]) => [id,{
    textContent:'', hidden:false, addEventListener(_event, callback){this.update=callback;}
  }]));
  Object.assign(nodes.headcount,{max:'10000',valueAsNumber:12});
  const selected={value:'book'};
  nodes.format.querySelector=()=>selected;
  vm.runInNewContext(js,{document:{getElementById:id=>nodes[id]},Intl,Number,Object});
  return {nodes,selected};
}

test('published calculator itemizes approved rates and responds to format and count',()=>{
  const {nodes,selected}=calculator();
  assert.equal(nodes.total.textContent,'$832.40');
  assert.equal(nodes.instructor.textContent,'$350.00');
  assert.equal(nodes.supplies.textContent,'$240.00');
  assert.equal(nodes.material.textContent,'$242.40');
  selected.value='heartcode';
  nodes.format.update();
  assert.equal(nodes.total.textContent,'$1,046.00');
  assert.equal(nodes.material.textContent,'$456.00');
  nodes.headcount.valueAsNumber=8;
  nodes.headcount.update();
  assert.equal(nodes.total.textContent,'$814.00');
});

test('invalid headcounts never show a total and the page cannot book or charge',()=>{
  const {nodes}=calculator();
  for (const count of [0,-1,1.5,10001,NaN]) {
    nodes.headcount.valueAsNumber=count;
    nodes.headcount.update();
    assert.equal(nodes.estimate.hidden,true);
    assert.equal(nodes['estimate-message'].hidden,false);
  }
  assert.doesNotMatch(html,/<form\b|stripe\.com|\bfetch\(|XMLHttpRequest|sendBeacon/i);
});
