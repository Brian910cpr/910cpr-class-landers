// Isolated pricing fixture, not a public route. Inputs must come from the private
// catalog and grant resolver. The caller must still consume the grant under the
// same transaction as the exact hold; this function never reserves a use.
export function snapshotPromo(order, grant, nowMs) {
  const reject=()=>{throw new Error('promo_not_eligible');};
  const ident=x=>typeof x==='string'&&/^[a-zA-Z0-9_-]{1,100}$/.test(x);
  const amount=x=>Number.isSafeInteger(x)&&x>=0&&x<=99999999;
  if(!order||!grant||grant.kind!=='retail-promo'||grant.active!==true||
     !ident(grant.id)||!ident(grant.revision)||!ident(order.profile)||order.profile!==grant.profile||
     order.currency!=='usd'||order.currency!==grant.currency||
     !Number.isSafeInteger(nowMs)||!Number.isSafeInteger(grant.startsMs)||!Number.isSafeInteger(grant.endsMs)||
     nowMs<grant.startsMs||nowMs>=grant.endsMs||
     !Array.isArray(order.students)||!order.students.length||order.students.length>20||
     !Array.isArray(grant.studentIndexes)||!grant.studentIndexes.length||
     new Set(grant.studentIndexes).size!==grant.studentIndexes.length||
     grant.studentIndexes.some(i=>!Number.isSafeInteger(i)||i<0||i>=order.students.length)) reject();
  const fixed=grant.method==='fixed';
  if(fixed ? !amount(grant.value)||grant.value===0 :
     grant.method!=='basis-points'||!Number.isSafeInteger(grant.value)||grant.value<1||grant.value>10000) reject();
  let subtotal=0,discount=0;
  const students=order.students.map((s,i)=>{
    if(!s||!amount(s.base)||s.base===0||!amount(s.addOns))reject();
    const cut=grant.studentIndexes.includes(i)?(fixed?Math.min(grant.value,s.base):Math.floor(s.base*grant.value/10000)):0;
    subtotal+=s.base+s.addOns;discount+=cut;
    return {index:i,base:s.base,addOns:s.addOns,discount:cut,total:s.base+s.addOns-cut};
  });
  if(!amount(subtotal)||discount<=0||subtotal<=discount)reject();
  return {grantId:grant.id,grantRevision:grant.revision,profile:order.profile,currency:order.currency,subtotal,discount,total:subtotal-discount,students};
}
