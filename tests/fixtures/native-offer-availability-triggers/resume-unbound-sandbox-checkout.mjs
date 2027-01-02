// Isolated fixture only: recover the binding, then use the existing paid-order gate.
import {recoverSandboxCheckoutBinding} from './recover-sandbox-checkout-binding.mjs';
import {reconcileMissedSandboxNotice} from './reconcile-missed-sandbox-notice.mjs';

export async function resumeUnboundSandboxCheckout(order,{account,now,list,attachAndRead,payment}={}) {
 if(payment?.account!==account || [payment?.loadBoundOrder,payment?.retrieve,payment?.applyPaid].some(f=>typeof f!=='function'))
   throw Error('invalid_sandbox_recovery_dependencies');
 const binding=await recoverSandboxCheckoutBinding(order,{account,now,list,attachAndRead});
 if(binding!=='bound_for_reconciliation')return {status:binding};
 return reconcileMissedSandboxNotice(payment,order.id);
}
