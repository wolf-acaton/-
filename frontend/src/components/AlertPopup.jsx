import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { UrgentBadge, alertLabel, isUrgentType, playAlertSound, useAlerts } from "../alerts.jsx";

function formatLeft(ms) {
  const total = Math.max(0, Math.ceil(ms / 1000));
  const minutes = Math.floor(total / 60);
  const seconds = String(total % 60).padStart(2, "0");
  return `${minutes}:${seconds}`;
}

function Countdown({ alert }) {
  const end = alert.shownAt + alert.countdown_minutes * 60 * 1000;
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const left = end - now;
  if (left <= 0) return <p className="countdown">הזמן עבר, המערכת מכבה את המזגנים</p>;
  return (
    <p className="countdown">
      המזגנים ייכבו בעוד <strong dir="ltr">{formatLeft(left)}</strong>
    </p>
  );
}

export default function AlertPopup() {
  const { popups: allPopups, closePopup, respond } = useAlerts();
  const popups = allPopups.filter(isUrgentType);
  // התראה דחופה (#46) מוצגת לפני כל השאר
  const alert = popups.find((a) => a.is_urgent) ?? popups[0];
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (alert) playAlertSound(alert.is_urgent);
    setError("");
  }, [alert?.id]);

  if (!alert) return null;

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
    <div className="popup-backdrop">
      <div
        className={alert.is_urgent ? "popup popup-urgent" : "popup"}
        role="alertdialog"
        aria-labelledby="popup-title"
      >
        <h2 id="popup-title">
          <UrgentBadge alert={alert} /> {alertLabel(alert.type)}
        </h2>
        {alert.room_id && (
          <p>
            {alert.is_urgent ? (
              <Link to={`/rooms/${alert.room_id}`} onClick={() => closePopup(alert.id)}>
                לחדר {alert.room_id}
              </Link>
            ) : (
              `חדר ${alert.room_id}`
            )}
          </p>
        )}
        <p>{alert.message}</p>
        {alert.needs_response ? (
          <>
            {alert.countdown_minutes && <Countdown alert={alert} />}
            <div className="popup-buttons">
              <button disabled={busy} onClick={() => choose("keep_on")}>להשאיר פועל</button>
              <button disabled={busy} onClick={() => choose("turn_off")}>לכבות עכשיו</button>
              <button disabled={busy} onClick={() => closePopup(alert.id)}>
                סגור בלי לבחור
              </button>
            </div>
          </>
        ) : (
          <div className="popup-buttons">
            <button onClick={() => closePopup(alert.id)}>סגור</button>
          </div>
        )}
        {error && <p className="error">{error}</p>}
        {popups.length > 1 && <p className="note">ועוד {popups.length - 1} התראות</p>}
      </div>
    </div>
  );
}
