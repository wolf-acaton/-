// חלון באמצע המסך, רק להתראה שצריך להחליט עליה (חדר ריק, #25) או לדחופה (#46).
// כל השאר מופיעות בפינה (AlertToasts.jsx).

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { alertLook } from "../alertLook.js";
import {
  UrgentBadge,
  alertLabel,
  playAlertSound,
  useAlerts,
} from "../alerts.jsx";
import { Icon } from "./Icons.jsx";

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
  if (left <= 0) {
    return (
      <div className="countdown">
        <span>הזמן עבר, המערכת מכבה את המזגנים</span>
      </div>
    );
  }
  return (
    <div className="countdown">
      <span>המזגנים ייכבו בעוד</span>
      <strong dir="ltr">{formatLeft(left)}</strong>
    </div>
  );
}

export default function AlertPopup() {
  const { popups, closePopup, respond } = useAlerts();
  const alert = popups.find((a) => a.is_urgent) ?? popups[0];
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (alert) playAlertSound(alert.is_urgent);
    setError("");
    // בכוונה רק לפי id: צליל ואיפוס שגיאה כשמגיעה התראה אחרת, לא בכל רענון של אותה התראה
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [alert?.id]);

  if (!alert) return null;
  const look = alertLook(alert);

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
        className={`popup popup-${look.tone} ${alert.is_urgent ? "popup-urgent" : ""}`}
        role="alertdialog"
        aria-labelledby="popup-title"
      >
        <div className="popup-head">
          <span className={`alert-icon alert-icon-lg alert-${look.tone}`}>
            <Icon name={look.icon} size={24} />
          </span>
          <div>
            <h2 id="popup-title">
              {alertLabel(alert.type)} <UrgentBadge alert={alert} />
            </h2>
            {alert.room_id && (
              <Link
                className="popup-room"
                to={`/rooms/${alert.room_id}`}
                onClick={() => closePopup(alert.id)}
              >
                חדר {alert.room_id}
              </Link>
            )}
          </div>
        </div>
        <p className="popup-message">{alert.message}</p>
        {alert.needs_response ? (
          <>
            {alert.countdown_minutes && <Countdown alert={alert} />}
            <div className="popup-buttons">
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() => choose("turn_off")}
              >
                לכבות עכשיו
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => choose("keep_on")}
              >
                להשאיר פועל
              </button>
              <button
                type="button"
                className="ghost"
                disabled={busy}
                onClick={() => closePopup(alert.id)}
              >
                סגירה
              </button>
            </div>
          </>
        ) : (
          <div className="popup-buttons">
            <button
              type="button"
              className="primary"
              onClick={() => closePopup(alert.id)}
            >
              הבנתי
            </button>
          </div>
        )}
        {error && <p className="error">{error}</p>}
        {popups.length === 2 && (
          <p className="popup-more">עוד התראה אחת מחכה להחלטה</p>
        )}
        {popups.length > 2 && (
          <p className="popup-more">
            עוד {popups.length - 1} התראות מחכות להחלטה
          </p>
        )}
      </div>
    </div>
  );
}
