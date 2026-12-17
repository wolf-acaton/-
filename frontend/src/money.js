// 12.5 -> "12.50 ₪"
export function formatIls(amount) {
  return amount.toLocaleString("he-IL", { style: "currency", currency: "ILS" });
}
