// Disposable fixture only. Consume already server-validated profile inputs, not client JSON.
const record=x=>x!==null&&typeof x==='object'&&!Array.isArray(x);
const cents=x=>Number.isSafeInteger(x)&&x>=0&&x<=10000000;
const key=x=>typeof x==='string'&&/^[A-Za-z0-9_-]{1,180}$/.test(x);
const guard=x=>{if(!x)throw Error('sandbox_projection_mismatch');};

export function freezeSandboxManualOptions(intake,quote,catalog) {
 guard(record(intake)&&record(quote)&&catalog instanceof Map&&intake.currency==='usd'&&quote.currency==='usd'&&
  intake.offerId===quote.offerId&&intake.profileKey===quote.profileKey&&intake.profileVersion===quote.profileVersion&&
  cents(quote.unitCents)&&quote.unitCents>0&&cents(intake.amountCents)&&
  Array.isArray(intake.students)&&intake.students.length===quote.quantity&&quote.quantity>0&&quote.quantity<=10);
 const projected=intake.students.map((s,clientIndex)=>{
   guard(record(s)&&record(s.wire)&&Array.isArray(s.addons)&&Array.isArray(s.selectedChoices)&&record(s.bindings));
   let total=quote.unitCents;
   const seen=new Set();
   const selected_addons=s.addons.map(o=>{
     guard(record(o)&&key(o.key)&&o.quantity===1&&!seen.has(o.key));
     seen.add(o.key);
     const a=catalog.get(o.key);
     if(!record(a)||a.inventory_required!==false||a.fulfillment!=='manual')
       throw Error('sandbox_addon_inventory_or_fulfillment_unverified');
     guard(cents(a.unit_cents)&&typeof a.display_name==='string'&&a.display_name.trim().length>0);
     total+=a.unit_cents;
     return {key:o.key,quantity:1,unit_cents:a.unit_cents,display_name:a.display_name,inventory_required:false,
       ...(typeof a.manufacturer_sku==='string'&&a.manufacturer_sku?{manufacturer_sku:a.manufacturer_sku}:{})};
   });
   guard(cents(total)&&total===s.amountCents);
   return {unit_amount:total,selected_options:{clientIndex},selected_addons};
 });
 const total=projected.reduce((s,r)=>s+r.unit_amount,0);
 guard(cents(total)&&total===intake.amountCents);
 const plain={total,students:projected,
  profileSnapshot:{profileKey:intake.profileKey,profileVersion:intake.profileVersion,offerId:intake.offerId,
   inputs:intake.students.map(s=>structuredClone({fields:s.wire,selectedChoices:s.selectedChoices,bindings:s.bindings}))}};
 const freeze=x=>{if(x&&typeof x==='object'){Object.values(x).forEach(freeze);Object.freeze(x);}return x;};
 return freeze(plain);
}
