// החלפת סיסמה אישית, זמינה לכל משתמשת בכל זמן, דרך כפתור בתפריט (אישיו #126).
// לא חובה - זו אופציה בלבד, לא מסך איפוס כפוי.

import { useState } from "react";
import { apiPut } from "../api.js";
import { useSave } from "../useSave.js";
import { Icon } from "./Icons.jsx";

const EMPTY = { current: "", next: "", confirm: "" };

export default function ChangePasswordPopup({ onClose }) {
  const [form, setForm] = useState(EMPTY);
  const [mismatch, setMismatch] = useState(false);
  const [save, state, edited] = useSave(async () => {
    await apiPut("/api/me/password", { current_password: form.current, new_password: form.next });
    setForm(EMPTY);
  });

  function set(field) {
    return (value) => {
      setForm((f) => ({ ...f, [field]: value }));
      setMismatch(false);
      edited();
    };
  }

  async function submit(e) {
    e.preventDefault();
    if (form.next !== form.confirm) {
      setMismatch(true);
      return;
    }
    await save();
  }

  return (
    <div className="popup-backdrop" onClick={onClose}>
      <div className="popup popup-teal" onClick={(e) => e.stopPropagation()}>
        <div className="popup-head">
          <span className="alert-icon">
            <Icon name="key" />
          </span>
          <h2>החלפת סיסמה</h2>
        </div>
        <form onSubmit={submit} className="password-form">
          <label>
            סיסמה נוכחית
            <input dir="ltr" type="password" value={form.current} onChange={(e) => set("current")(e.target.value)}
              required autoFocus />
          </label>
          <label>
            סיסמה חדשה
            <input dir="ltr" type="password" value={form.next} onChange={(e) => set("next")(e.target.value)}
              required minLength={4} />
          </label>
          <label>
            אימות סיסמה חדשה
            <input dir="ltr" type="password" value={form.confirm} onChange={(e) => set("confirm")(e.target.value)}
              required minLength={4} />
          </label>
          {mismatch && <p className="error" role="alert">הסיסמה החדשה והאימות לא תואמים</p>}
          {state.message && (
            <p className={state.failed ? "error" : "saved"} role={state.failed ? "alert" : "status"}>
              {state.message}
            </p>
          )}
          <div className="popup-buttons">
            <button type="submit" disabled={state.saving}>שמירה</button>
            <button type="button" className="ghost" onClick={onClose} disabled={state.saving}>ביטול</button>
          </div>
        </form>
      </div>
    </div>
  );
}
