import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const source=readFileSync(new URL('../supabase/functions/maxim-portal/index.ts',import.meta.url),'utf8');
const migration=readFileSync(new URL('../supabase/migrations/20260827220000_landerware_unified_registration.sql',import.meta.url),'utf8');
const simulated=source.slice(source.indexOf('function buildMaximSimulatedEmails('),source.indexOf('function calendarDayDifference('));
const student=simulated.split('template: "maxim_student_registration_confirmation"')[1].split('template: "maxim_internal_registration_notice"')[0];
const internal=simulated.split('template: "maxim_internal_registration_notice"')[1];
const values=source.split('const confirmationValues: Record<string, string> = {')[1].split('\n  };')[0];

test('corporate simulated student copy excludes billing but preserves training and rescheduling',()=>{
 assert.ok(student);
 assert.match(student,/courseName/);
 assert.match(student,/displayDateTime/);
 assert.match(student,/locationLabel/);
 assert.match(student,/If you need to change this class/);
 assert.doesNotMatch(student,/\b(?:bill(?:ed|ing)?|pay(?:ment|er)?|promo code|invoice|price)\b|billingAccount/i);
});
test('internal notice retains billing information',()=>{
 assert.match(internal,/Billing: \$\{input\.billingAccount\}/);
});
test('queued corporate student confirmation has empty payer substitution',()=>{
 assert.match(values,/payer_message:\s*""/);
 assert.match(values,/session_message:/);
 assert.match(values,/requirement_message:/);
 const standard=migration.match(/\('standard-registration-confirmation-v1','([^']+)','([^']+)'\)/);
 assert.ok(standard);
 const body=standard[2].replace(/\{\{([a-z_]+)\}\}/g,(_,k)=>({first_name:'Student',display_name:'BLS Provider',session_message:'Saturday 11:30; Classroom',payer_message:''})[k]||'');
 assert.match(body,/BLS Provider/);
 assert.match(body,/Saturday 11:30/);
 assert.doesNotMatch(body,/\b(?:bill(?:ed|ing)?|pay(?:ment|er)?|promo code|invoice|price)\b/i);
});
