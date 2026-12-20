const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const migration = fs.readFileSync(path.join(
  __dirname,
  '..',
  'supabase',
  'migrations',
  '20261220150000_bls_renewal_checkout_canary_identity.sql',
), 'utf8');

test('canary binds only the reviewed BLS Renewal session and stays default-off', () => {
  assert.match(migration, /83b77a8a-5353-4192-a4f5-7d313de1501a/g);
  assert.match(migration, /enrollware_course_id is distinct from '359474'/);
  assert.match(migration, /unit_amount is distinct from 7500/);
  assert.match(migration, /registration_backend is distinct from 'landerware'/);
  assert.match(migration, /registration_status is distinct from 'open'/);
  assert.match(migration, /visibility is distinct from 'public'/);
  assert.match(migration, /v_profile\.active is not false/);
  assert.match(migration, /bls_renewal_canary_activated_early/);

  assert.doesNotMatch(migration, /set\s+active\s*=\s*true/i);
  assert.doesNotMatch(migration, /insert\s+into\s+public\.landerware_messages/i);
  assert.doesNotMatch(migration, /update\s+public\.registrations/i);
  assert.doesNotMatch(migration, /update\s+public\.landerware_checkout_delivery_config/i);
});

test('canary identity write is conflict-safe and does not alter capacity', () => {
  assert.match(migration, /external_class_id is not null[\s\S]+identity_conflict/);
  assert.match(migration, /other\.external_class_id = v_expected_external_id/);
  assert.match(migration, /set external_class_id = v_expected_external_id/);
  assert.doesNotMatch(migration, /set[\s\S]{0,120}max_students\s*=/i);
});
