// הודעה בעברית לשגיאה שהגיעה מ-apiGet / apiPost
export function errorText(error) {
  if (!error.status) return "השרת לא זמין. כדאי לנסות שוב בעוד רגע";
  if (error.status >= 500) return "שגיאה בשרת. כדאי לנסות שוב";
  return error.message; // ההודעה בעברית מהשרת
}
