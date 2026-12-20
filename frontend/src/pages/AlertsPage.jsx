// מסך ההתראות (אישיו #25, עיצוב #108): רשימה לפי ימים, עם סינון לפי חדשות / מחכות להחלטה / התראות הערב.

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiGet } from "../api.js";
import { alertLook } from "../alertLook.js";
import { UrgentBadge, alertLabel, useAlerts } from "../alerts.jsx";
import { Icon } from "../components/Icons.jsx";
import "./AlertsPage.css";

const FILTERS = [
  { key: "all", label: "הכול", test: (a) => !a.is_evening },
  { key: "unread", label: "חדשות", test: (a) => !a.is_read },
  { key: "decide", label: "מחכות להחלטה", test: (a) => a.needs_response },
  { key: "evening", label: "התראות הערב", test: (a) => a.is_evening },
];

function dayKey(timestamp) {
  return timestamp.slice(0, 10);
}

function dayTitle(key) {
  const today = new Date();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  const local = (d) => d.toLocaleDateString("sv-SE");
  if (key === local(today)) return "היום";
  if (key === local(yesterday)) return "אתמול";
  const [y, m, d] = key.split("-");
  return `${Number(d)}.${Number(m)}.${y}`;
}

function Target({ alert }) {
  if (alert.room_id) {
    return (
      <Link className="alert-target" to={`/rooms/${alert.room_id}`}>
        חדר {alert.room_id}
      </Link>
    );
  }
  if (alert.ac_id) {
    return (
      <span className="alert-target">
        <bdi dir="ltr">{alert.ac_id}</bdi>
      </span>
    );
  }
  return null;
}

function AlertRow({ alert, onRead, onRespond }) {
  const look = alertLook(alert);
  const classes = [
    "alert-row",
    alert.is_read ? "" : "is-new",
    alert.is_urgent ? "is-urgent" : "",
  ];
  return (
    <li className={classes.join(" ").trim()}>
      <span className={`alert-icon alert-${look.tone}`}>
        <Icon name={look.icon} size={18} />
      </span>
      <div className="alert-row-main">
        <div className="alert-row-title">
          <span>{alertLabel(alert.type)}</span>
          <UrgentBadge alert={alert} />
          <Target alert={alert} />
        </div>
        <div className="alert-row-message">{alert.message}</div>
        {alert.outcome && (
          <span className="alert-outcome">{alert.outcome}</span>
        )}
        {(alert.needs_response || !alert.is_read) && (
          <div className="alert-row-actions">
            {alert.needs_response && (
              <>
                <button
                  type="button"
                  className="primary sm"
                  onClick={() => onRespond(alert.id, "turn_off")}
                >
                  לכבות עכשיו
                </button>
                <button
                  type="button"
                  className="sm"
                  onClick={() => onRespond(alert.id, "keep_on")}
                >
                  להשאיר פועל
                </button>
              </>
            )}
            {!alert.is_read && (
              <button
                type="button"
                className="ghost sm"
                onClick={() => onRead(alert.id)}
              >
                סימון כנקרא
              </button>
            )}
          </div>
        )}
      </div>
      <time className="alert-time" dateTime={alert.timestamp}>
        {alert.timestamp.slice(11, 16)}
      </time>
    </li>
  );
}

function summary(alerts) {
  const fresh = alerts.filter((a) => !a.is_read).length;
  const decide = alerts.filter((a) => a.needs_response).length;
  if (!fresh && !decide) return "אין התראות חדשות";
  const parts = [];
  if (fresh) parts.push(fresh === 1 ? "אחת חדשה" : `${fresh} חדשות`);
  if (decide)
    parts.push(decide === 1 ? "אחת מחכה להחלטה" : `${decide} מחכות להחלטה`);
  return parts.join(" · ");
}

export default function AlertsPage() {
  const { version, markRead, markAllRead, respond } = useAlerts();
  const [alerts, setAlerts] = useState(null);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("all");

  useEffect(() => {
    apiGet("/api/alerts?limit=200")
      .then(setAlerts)
      .catch((e) => setError(e.message));
  }, [version]);

  async function handle(action) {
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e.message);
    }
  }

  const onRead = (id) => handle(() => markRead(id));
  const onRespond = (id, choice) => handle(() => respond(id, choice));

  if (alerts === null)
    return error ? (
      <p className="error">{error}</p>
    ) : (
      <p className="faint">טוענת...</p>
    );

  const unreadIds = alerts.filter((a) => !a.is_read).map((a) => a.id);
  const shown = alerts.filter(FILTERS.find((f) => f.key === filter).test);
  const days = [];
  for (const alert of shown) {
    const key = dayKey(alert.timestamp);
    if (days.at(-1)?.key !== key) days.push({ key, alerts: [] });
    days.at(-1).alerts.push(alert);
  }
  const count = (key) =>
    alerts.filter(FILTERS.find((f) => f.key === key).test).length;

  return (
    <div className="alerts-page">
      <div className="page-head">
        <div>
          <h1>התראות</h1>
          <p>{summary(alerts)}</p>
        </div>
        {unreadIds.length > 0 && (
          <button
            type="button"
            onClick={() => handle(() => markAllRead(unreadIds))}
          >
            סימון הכול כנקרא
          </button>
        )}
      </div>

      <div className="chips alerts-filters" role="group" aria-label="סינון">
        {FILTERS.map(({ key, label }) => {
          const n = key === "unread" || key === "decide" ? count(key) : 0;
          return (
            <button
              key={key}
              type="button"
              className={key === filter ? "on" : undefined}
              aria-pressed={key === filter}
              onClick={() => setFilter(key)}
            >
              {label}
              {n > 0 && <span className="chip-count">{n}</span>}
            </button>
          );
        })}
      </div>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {days.length === 0 && (
        <div className="alerts-empty">אין התראות להצגה</div>
      )}
      {days.map((day) => (
        <section key={day.key} className="alerts-day">
          <h2>{dayTitle(day.key)}</h2>
          <ul className="alerts-list">
            {day.alerts.map((a) => (
              <AlertRow
                key={a.id}
                alert={a}
                onRead={onRead}
                onRespond={onRespond}
              />
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
