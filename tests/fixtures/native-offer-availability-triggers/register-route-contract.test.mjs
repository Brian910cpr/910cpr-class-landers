// Candidate routing contract only. Production form and payment paths are unchanged.
import assert from 'node:assert/strict';
import {test} from 'node:test';

function chooseRoute(entries) {
  const routed = entries.filter(([key]) => key === 'session' || key === 'offer');
  const dynamic = routed.some(([key, value]) => key === 'offer' || /^lw-offer-/i.test(value ?? ''));
  if (!dynamic) return 'legacy';
  if (routed.length !== 1 ||
      routed[0][0] !== 'session' ||
      !/^lw-offer-v2-[0-9a-f]{64}$/.test(routed[0][1]) ||
      entries.some(([key]) => ['order','paid','recover'].includes(key))) return 'invalid';
  return 'dynamic';
}
const offer = 'lw-offer-v2-'+'b'.repeat(64);
const cases = [
  ['seated registration with attribution', [['session','known-seated'],['utm_source','text']], 'legacy'],
  ['existing recovery with no offer', [['recover','opaque-token']], 'legacy'],
  ['existing paid return with no offer', [['order','known-order'],['paid','1']], 'legacy'],
  ['new dynamic session with attribution', [['session',offer],['utm_source','text']], 'dynamic'],
  ['duplicate session cannot silently pick one', [['session','known-seated'],['session',offer]], 'invalid'],
  ['old preview alias is never accepted on public route', [['offer',offer]], 'invalid'],
  ['unsupported dynamic version cannot fall back to legacy', [['session','lw-offer-v1-example']], 'invalid'],
  ['cannot mix payment recovery with new offer', [['recover','opaque-token'],['session',offer]], 'invalid'],
  ['cannot mix paid result with new offer', [['order','known-order'],['paid','1'],['session',offer]], 'invalid'],
  ['malformed offer cannot fall back to legacy', [['session','lw-offer-v2-short']], 'invalid']
];
for(const [name, entries, expected] of cases) test(name,()=>assert.equal(chooseRoute(entries),expected));
