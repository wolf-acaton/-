// התראות לידיעה (#108): הודעה קטנה בפינה, ליד הפעמון, שנעלמת לבד.
// מוצגות לכל היותר שתיים. כשמגיעות עוד, הן נספרות ב"ועוד", ולחיצה עליו פותחת את מסך ההתראות.

import { Link } from "react-router-dom";
import { alertLook } from "../alertLook.js";
import { alertLabel, useAlerts } from "../alerts.jsx";
import { Icon } from "./Icons.jsx";

export default function AlertToasts() {
  const { toasts, extra, closeToast, clearToasts } = useAlerts();
  if (toasts.length === 0) return null;

  return (
    <div className="toasts" role="status" aria-live="polite">
      {toasts.map((alert) => {
        const look = alertLook(alert);
        return (
          <div key={alert.id} className="toast">
            <span className={`alert-icon alert-${look.tone}`}>
              <Icon name={look.icon} size={18} />
            </span>
            <div className="toast-text">
              <div className="toast-title">
                {alertLabel(alert.type)}
                {alert.room_id && (
                  <Link
                    to={`/rooms/${alert.room_id}`}
                    className="toast-room"
                    onClick={() => closeToast(alert.id)}
                  >
                    חדר {alert.room_id}
                  </Link>
                )}
              </div>
              <div className="toast-sub">{alert.message}</div>
            </div>
            <button
              type="button"
              className="toast-close"
              aria-label="סגירה"
              onClick={() => closeToast(alert.id)}
            >
              <Icon name="close" size={15} />
            </button>
          </div>
        );
      })}
      {extra > 0 && (
        <Link to="/alerts" className="toast-more" onClick={clearToasts}>
          ועוד {extra} {extra === 1 ? "התראה" : "התראות"} ←
        </Link>
      )}
    </div>
  );
}
