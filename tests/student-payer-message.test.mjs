import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { studentPayerMessage } from '../supabase/functions/landerware-registration/student-payer-message.mjs';

test('client-paid and ambiguous payer modes never disclose payer diagnostics', () => {
  for (const mode of ['corporate_client_pays','invoice_later','prepaid','free',null,undefined,'unrecognized']) {
    assert.equal(studentPayerMessage(mode), '');
  }
});
test('explicitly student-paid modes retain the existing confirmation diagnostic', () => {
  for (const mode of ['customer_pays','participant_self_pay','special_price']) {
    assert.equal(studentPayerMessage(mode), `Payer mode: ${mode}.`);
  }
});
test('registration confirmation uses durable payer mode, not mutable profile or request fields', () => {
  const source=readFileSync(new URL('../supabase/functions/landerware-registration/index.ts',import.meta.url),'utf8');
  assert.ok(source.includes('if(!existingMessage.length){const [registration]=await rest('));
  assert.ok(source.includes('select=payer_mode&limit=1'));
  assert.ok(source.includes('payer_message:studentPayerMessage(registration?.payer_mode)'));
  assert.ok(!source.includes('payer_message:`Payer mode:'));
});
