export function studentPayerMessage(mode) {
  // Only preserve the legacy diagnostic for explicitly student-paid modes.
  // Unknown and deferred payer modes do not authorize billing copy.
  return ["customer_pays", "participant_self_pay", "special_price"].includes(mode)
    ? `Payer mode: ${mode}.`
    : "";
}
