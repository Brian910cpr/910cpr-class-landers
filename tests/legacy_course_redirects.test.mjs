import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

for (const family of ['bls', 'acls', 'pals', 'heartsaver']) {
  test(family + ' alias preserves attribution and selection', () => {
    const html = fs.readFileSync('docs/' + family + '/index.html', 'utf8');
    const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
    let replaced;
    const location = {origin:'https://www.910cpr.com', search:'?utm_campaign=cpr_b2b_2026_11&utm_content=P0091&course=209810', hash:'#calendar', replace:url => {replaced=url;}};
    for (const script of scripts) vm.runInNewContext(script[1], {URL, window:{location}});
    assert.equal(replaced, 'https://www.910cpr.com/' + family + '.html' + location.search + location.hash);
    assert.ok(html.includes('href="/' + family + '.html"'));
    assert.ok(!html.includes('enrollware.com'));
  });
}
test('error recovery uses native schedule and avoids apex go redirect loops', () => {
  const html=fs.readFileSync('docs/404.html','utf8');
  assert.ok(html.includes('href="/schedule.html"'));
  assert.ok(!html.includes('enrollware.com'));
  const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];
  for (const hostname of ['www.910cpr.com','910cpr.com']) {
    let replaced;
    const location={hostname,pathname:'/go/live-offers',search:'?utm_content=P0091',hash:'#x',replace:u=>{replaced=u;}};
    vm.runInNewContext(script,{location});
    assert.equal(replaced,hostname==='www.910cpr.com'?'https://910cpr.com/go/live-offers?utm_content=P0091#x':undefined);
  }
});
