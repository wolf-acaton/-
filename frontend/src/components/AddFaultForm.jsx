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

// קודם בוחרים חדר (לפי קומות), ואז רק המזגנים של החדר מופיעים ככפתורים.
// בחדר עם מזגן אחד הוא נבחר לבד. מספר החדר בתחילת השם, כדי שאפשר יהיה להקליד אותו ברשימה.
function AcPicker({ rooms, value, onChange }) {
  const [roomId, setRoomId] = useState(() => rooms.find((r) => r.acs.some((ac) => ac.id === value))?.id ?? "");
  const withAcs = rooms.filter((room) => room.acs.length > 0);
  const floors = [...new Set(withAcs.map((room) => room.floor))].sort((a, b) => a - b);
  const room = withAcs.find((r) => r.id === roomId);

  function pickRoom(id) {
    setRoomId(id);
    const picked = withAcs.find((r) => r.id === id);
    onChange(picked?.acs.length === 1 ? picked.acs[0].id : "");
  }

  return (
    <>
      <label>
        חדר
        <select value={roomId} onChange={(e) => pickRoom(e.target.value)}>
          <option value="">בחירת חדר</option>
          {floors.map((floor) => (
            <optgroup key={floor} label={`קומה ${floor}`}>
              {withAcs
                .filter((r) => r.floor === floor)
                .map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name ? `${r.id} · ${r.name}` : r.id}
                  </option>
                ))}
            </optgroup>
          ))}
        </select>
      </label>
      {room && (
        <div className="add-fault-acs">
          <span className="add-fault-label">מזגן</span>
          <div className="chips" role="group" aria-label="מזגן">
            {room.acs.map((ac) => (
              <button
                key={ac.id}
                type="button"
                className={ac.id === value ? "on" : undefined}
                aria-pressed={ac.id === value}
                onClick={() => onChange(ac.id)}
              >
                <bdi dir="ltr">{ac.tag}</bdi>
                {ac.is_main === true && " · ראשי"}
                {ac.is_main === false && " · משני"}
              </button>
            ))}
          </div>
        </div>
      )}
    </>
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
      <AcPicker rooms={rooms} value={draft.ac_id} onChange={(value) => change("ac_id", value)} />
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
