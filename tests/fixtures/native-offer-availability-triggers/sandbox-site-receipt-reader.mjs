// Sandbox only. Consumes the private connector's table projection, not a public endpoint.
const columns=['event_id','session_id','order_id','amount_cents'];
export function createSandboxSiteReceiptReader({projectId,readTable}) {
 if(!/^appgprj_[a-z0-9]+$/.test(projectId??'')||typeof readTable!=='function')throw Error('sandbox_receipt_reader_scope');
 return async function loadReceipts({sessionId,orderId,limit}={}) {
  if(!/^cs_test_[a-zA-Z0-9]{1,250}$/.test(sessionId??'')||
     !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(orderId??'')||limit!==2)
   throw Error('sandbox_receipt_reader_scope');
  const r=await readTable({project_id:projectId,binding_name:'RECEIPTS',table_name:'stripe_sandbox_receipt',offset:0,limit:2});
  const p=r?.model_projection;
  if(r?.project_id!==projectId||r.binding_name!=='RECEIPTS'||r.table_name!=='stripe_sandbox_receipt'||
     r.offset!==0||r.limit!==2||r.has_more!==false||p?.next_offset!==null||p.truncated!==false||
     p.truncated_values!==0||p.omitted_rows!==0||p.omitted_columns!==0||
     !Array.isArray(r.columns)||r.columns.length!==columns.length||columns.some((c,i)=>r.columns[i]!==c)||
     !Array.isArray(r.rows)||r.rows.length>limit)throw Error('sandbox_receipt_read_required');
  if(r.rows.some(row=>!row||Object.keys(row).length!==columns.length||
      row.session_id!==sessionId||row.order_id!==orderId||row.amount_cents!==19000||
      !/^evt_[a-zA-Z0-9]{1,240}$/.test(row.event_id??'')))throw Error('sandbox_receipt_scope_mismatch');
  return r.rows.map(row=>({event_id:row.event_id,session_id:row.session_id,order_id:row.order_id,amount_cents:row.amount_cents}));
 };
}
