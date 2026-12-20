import { useState } from "react";
import { alertLabel, isUrgentType, useAlerts } from "../alerts.jsx";

function Toast({ alert }) {
  const { closePopup, respond } = useAlerts();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function choose(choice) {
    setBusy(true);
    setError("");
    try {
      await respond(alert.id, choice);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="toast" role="status">
      <button className="toast-close" aria-label="סגור" onClick={() => closePopup(alert.id)}>
        ×
      </button>
      <strong>{alertLabel(alert.type)}</strong>
      {alert.room_id && <span className="toast-room">חדר {alert.room_id}</span>}
      <p>{alert.message}</p>
      {alert.needs_response && (
        <div className="toast-buttons">
          <button disabled={busy} onClick={() => choose("keep_on")}>להשאיר פועל</button>
          <button disabled={busy} onClick={() => choose("turn_off")}>לכבות עכשיו</button>
        </div>
      )}
      {error && <p className="error">{error}</p>}
    </div>
  );
}

export default function AlertToast() {
  const { popups } = useAlerts();
  const regular = popups.filter((a) => !isUrgentType(a));
  if (regular.length === 0) return null;
  return (
    <div className="toast-stack">
      {regular.map((alert) => (
        <Toast key={alert.id} alert={alert} />
      ))}
    </div>
  );
}
