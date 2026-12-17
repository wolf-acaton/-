// הוספת תקלה שאב הבית ראה בעצמו (אישיו #26, FR-18): טפטוף, רעש, ריח – דברים שחיישן לא רואה.
// רק אב הבית רואה את הטופס. גם השרת בודק את זה ודוחה כל תפקיד אחר.
//
// שימוש במסך התקלות (#27): <AddFaultForm onAdded={(fault) => ...} />
// onAdded מקבלת את התקלה שנוספה, כמו שהשרת מחזיר אותה, כדי להוסיף אותה לרשימה מיד.

import { useEffect, useState } from "react";
import { apiGet, apiPost } from "../api.js";
import { useAuth } from "../useAuth.jsx";
import { errorText, useSave } from "../useSave.js";

const MAX_DESCRIPTION = 1000; // כמו בשרת (backend/faults.py)
const EMPTY_FAULT = { ac_id: "", description: "" };

function AcSelect({ rooms, value, onChange }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">בחירת מזגן</option>
      {rooms.map((room) => (
        <optgroup key={room.id} label={`חדר ${room.id}`}>
          {room.acs.map((ac) => (
            <option key={ac.id} value={ac.id}>
              {ac.tag}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}

function FaultForm({ onAdded }) {
  const [rooms, setRooms] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [draft, setDraft] = useState(EMPTY_FAULT);
  const [add, state, edited] = useSave(async () => {
    onAdded(await apiPost("/api/faults", draft));
    setDraft(EMPTY_FAULT);
  });
  const change = (field, value) => {
    setDraft({ ...draft, [field]: value });
    edited();
  };
  const ready = draft.ac_id !== "" && draft.description.trim() !== "";

  useEffect(() => {
    let cancelled = false;
    apiGet("/api/rooms")
      .then((list) => {
        if (!cancelled) setRooms(list);
      })
      .catch((error) => {
        if (!cancelled) setLoadError(errorText(error));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (loadError) return <p className="error" role="alert">{loadError}</p>;
  if (!rooms) return <p>טוענת...</p>;

  const submit = (event) => {
    event.preventDefault();
    add();
  };

  return (
    <form className="add-fault" onSubmit={submit}>
      <h2>הוספת תקלה</h2>
      <p>לדברים שחיישן לא רואה, כמו טפטוף, רעש או ריח.</p>
      <label>
        מזגן
        <AcSelect rooms={rooms} value={draft.ac_id} onChange={(value) => change("ac_id", value)} />
      </label>
      <label>
        מה ראית?
        <textarea rows={3} maxLength={MAX_DESCRIPTION} value={draft.description}
                  onChange={(e) => change("description", e.target.value)} />
      </label>
      <button type="submit" disabled={!ready || state.saving}>
        הוספת תקלה
      </button>{" "}
      {state.message && (
        <span className={state.failed ? "error" : "saved"} role={state.failed ? "alert" : "status"}>
          {state.message}
        </span>
      )}
    </form>
  );
}

export default function AddFaultForm({ onAdded = () => {} }) {
  const { user } = useAuth();
  if (user.role !== "caretaker") return null;
  return <FaultForm onAdded={onAdded} />;
}
