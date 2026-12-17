// שמירה בשרת מטופס, עם הודעה בעברית. משמש את מסך ההגדרות (#14) ואת הוספת התקלה (#26).

import { useState } from "react";

export function errorText(error) {
  if (!error.status) return "השרת לא זמין. כדאי לנסות שוב בעוד רגע";
  if (error.status >= 500) return "שגיאה בשרת. כדאי לנסות שוב";
  return error.message; // ההודעה בעברית מהשרת
}

// שמירה של שורה אחת: שולחת לשרת, ומחזיקה את מצב השמירה ואת ההודעה.
// edited() מוחקת את ההודעה כשמשנים את הערך, כדי ש"נשמר" לא יופיע ליד ערך שעוד לא נשמר.
export function useSave(send) {
  const [state, setState] = useState({ saving: false, message: "", failed: false });
  const edited = () => setState((s) => ({ ...s, message: "", failed: false }));
  async function save() {
    setState({ saving: true, message: "", failed: false });
    try {
      await send();
      setState({ saving: false, message: "נשמר", failed: false });
    } catch (error) {
      setState({ saving: false, message: errorText(error), failed: true });
    }
  }
  return [save, state, edited];
}
