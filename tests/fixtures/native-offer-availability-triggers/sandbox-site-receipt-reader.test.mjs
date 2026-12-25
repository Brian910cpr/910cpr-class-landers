import test from 'node:test';
import assert from 'node:assert/strict';
import {createSandboxSiteReceiptReader} from './sandbox-site-receipt-reader.mjs';
const projectId='appgprj_fixture';
const sessionId='cs_test_Expected';
const orderId='aa000000-0000-0000-0000-000000000000';
const args={sessionId,orderId,limit:2};
const row={event_id:'evt_Fixture',session_id:sessionId,order_id:orderId,amount_cents:19000};
const standard={project_id:projectId,binding_name:'RECEIPTS',table_name:'stripe_sandbox_receipt',
 offset:0,limit:2,has_more:false,columns:Object.keys(row),
 model_projection:{next_offset:null,truncated:false,truncated_values:0,omitted_columns:0,omitted_rows:0},rows:[]};
test('owner-only readback uses exactly one bounded page and recognizes no receipt or exact receipt',async()=>{
 for(const rows of [[],[row]]){
  const reader=createSandboxSiteReceiptReader({projectId,readTable:async query=>{
   assert.deepEqual(query,{project_id:projectId,binding_name:'RECEIPTS',table_name:'stripe_sandbox_receipt',offset:0,limit:2});
   return {...standard,rows};
  }});
  assert.deepEqual(await reader(args),rows);
 }
});
test('cannot treat truncated, redacted or mismatched data as valid receipt evidence',async()=>{
 for(const answer of [{...standard,project_id:'appgprj_other'},{...standard,has_more:true},
  {...standard,model_projection:{...standard.model_projection,omitted_rows:1}},
  {...standard,columns:['event_id']},{...standard,rows:[{...row,amount_cents:'19000'}]},
  {...standard,rows:[{...row,session_id:'cs_test_Other'}]},
  {...standard,rows:[{...row,customer_email:'not-allowed@example.invalid'}]}]){
  const reader=createSandboxSiteReceiptReader({projectId,readTable:async()=>answer});
  await assert.rejects(reader(args),/sandbox_receipt_(?:read_required|scope_mismatch)/);
 }
 await assert.rejects(createSandboxSiteReceiptReader({projectId,readTable:()=>assert.fail()})(
  {...args,sessionId:'cs_live_Invalid'}),/sandbox_receipt_reader_scope/);
});
