import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';

const sourceURL = new URL('../supabase/functions/landerware-registration/index.ts', import.meta.url);
const helperURL = new URL('./student-payer-message.mjs', sourceURL);
const source = readFileSync(sourceURL, 'utf8')
  .replace('import "jsr:@supabase/functions-js/edge-runtime.d.ts";', '')
  .replace('"./student-payer-message.mjs"', JSON.stringify(helperURL.href));

// Execute the actual TypeScript handler with only the Deno host and REST boundary
// mocked. No network, production database, credentials, or real recipients.
test('registration handler renders durable payer, retries and avoids duplicate queued messages', async (t) => {
  let handler;
  const oldDeno = globalThis.Deno;
  const oldFetch = globalThis.fetch;
  const state = { mode: 'corporate_client_pays', failRead: false, failWrite: false, messages: [], rpcKeys: [], payerReads: 0 };
  const respond = (value, status = 200) => new Response(JSON.stringify(value), { status });
  globalThis.Deno = {
    env: { get: (key) => ({ SUPABASE_URL: 'https://mock.invalid', SUPABASE_SERVICE_ROLE_KEY: 'synthetic' })[key] },
    serve: (fn) => { handler = fn; },
  };
  globalThis.fetch = async (input, init = {}) => {
    const url = new URL(input);
    assert.equal(url.origin, 'https://mock.invalid');
    const resource = url.pathname.replace('/rest/v1/', '');
    if (resource === 'landerware_registration_profiles') {
      return respond([{ profile_key: 'synthetic', display_name: 'BLS Provider', requirements: [],
        confirmation_template_key: 'synthetic-template', payer_policy: { mode: 'customer_pays' } }]);
    }
    if (resource === 'rpc/landerware_register') {
      state.rpcKeys.push(JSON.parse(init.body).p_idempotency_key);
      return respond({ registrationId: 'synthetic-registration', personId: 'synthetic-person', sessionId: 'synthetic-session' });
    }
    if (resource === 'landerware_registration_requirements') return respond([]);
    if (resource === 'landerware_confirmation_templates') return respond([{
      template_key: 'synthetic-template', delivery_provider: 'synthetic',
      subject_template: 'Training: {{display_name}}',
      body_template: 'Hello {{first_name}}. {{session_message}} {{requirement_message}} {{payer_message}}',
    }]);
    if (resource === 'landerware_registrations') {
      state.payerReads++;
      if (state.failRead) return respond({ message: 'synthetic_payer_read_failed' }, 503);
      return respond(state.mode === null ? [] : [{ payer_mode: state.mode }]);
    }
    if (resource === 'landerware_messages') {
      if (init.method === 'POST') {
        if (state.failWrite) return respond({ message: 'synthetic_queue_write_failed' }, 503);
        const message = JSON.parse(init.body);
        assert.ok(!state.messages.some((m) => m.idempotency_key === message.idempotency_key));
        state.messages.push(message);
        return respond([{ id: 'synthetic-message' }], 201);
      }
      return respond(state.messages.map(() => ({ id: 'synthetic-message' })));
    }
    throw new Error('Unexpected mock REST call: ' + resource);
  };
  const reset = (mode) => Object.assign(state, { mode, failRead: false, failWrite: false, messages: [], rpcKeys: [], payerReads: 0 });
  try {
    const js = stripTypeScriptTypes(source, { mode: 'transform' });
    await import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'));
    assert.equal(typeof handler, 'function');
    const submit = () => {
      const form = new FormData();
      form.set('firstName', 'Student');
      form.set('lastName', 'Example');
      form.set('email', 'student@example.invalid');
      return handler(new Request('https://mock.invalid/landerware-registration/register/synthetic', {
        method: 'POST', headers: { 'idempotency-key': 'fixed-key' }, body: form,
      }));
    };
    const checkTrainingOnly = () => {
      assert.equal(state.messages.length, 1);
      const m = state.messages[0];
      assert.equal(m.recipient, 'student@example.invalid');
      assert.equal(m.delivery_status, 'pending');
      assert.equal(m.idempotency_key, 'registration-confirmation:synthetic-registration');
      assert.match(m.subject, /BLS Provider/);
      assert.match(m.body_text, /Your session is selected/);
      assert.doesNotMatch(m.subject + ' ' + m.body_text, /\b(?:bill(?:ed|ing)?|pay(?:ment|er)?|invoice|price|promo code)\b/i);
    };
    await t.test('durable client-paid mode overrides self-paid profile and queued replay skips payer lookup', async () => {
      reset('corporate_client_pays');
      assert.equal((await submit()).status, 200);
      checkTrainingOnly();
      state.failRead = true;
      assert.equal((await submit()).status, 200);
      checkTrainingOnly();
      assert.equal(state.payerReads, 1);
      assert.deepEqual(state.rpcKeys, ['synthetic:fixed-key', 'synthetic:fixed-key']);
    });
    await t.test('failed payer read produces no message; same-key retry queues once', async () => {
      reset('corporate_client_pays');
      state.failRead = true;
      assert.equal((await submit()).status, 500);
      assert.equal(state.messages.length, 0);
      state.failRead = false;
      assert.equal((await submit()).status, 200);
      checkTrainingOnly();
      assert.equal(new Set(state.rpcKeys).size, 1);
    });
    await t.test('failed queue write can retry with same key', async () => {
      reset('invoice_later');
      state.failWrite = true;
      assert.equal((await submit()).status, 500);
      assert.equal(state.messages.length, 0);
      state.failWrite = false;
      assert.equal((await submit()).status, 200);
      checkTrainingOnly();
      assert.equal(new Set(state.rpcKeys).size, 1);
    });
    await t.test('missing durable row suppresses diagnostic; explicit self-pay preserves existing diagnostic', async () => {
      reset(null);
      assert.equal((await submit()).status, 200);
      checkTrainingOnly();
      reset('customer_pays');
      assert.equal((await submit()).status, 200);
      assert.equal(state.messages.length, 1);
      assert.match(state.messages[0].body_text, /Payer mode: customer_pays/);
    });
  } finally {
    globalThis.fetch = oldFetch;
    if (oldDeno === undefined) delete globalThis.Deno;
    else globalThis.Deno = oldDeno;
  }
});
