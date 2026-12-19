import { useEffect, useState } from "react";
import { apiGet } from "../api.js";
import { UrgentBadge, alertLabel, useAlerts } from "../alerts.jsx";

function formatTime(timestamp) {
  const [date, time] = timestamp.split("T");
  const [y, m, d] = date.split("-");
  return `${d}/${m}/${y} ${time.slice(0, 5)}`;
}

function AlertRow({ alert, onRead, onRespond }) {
  return (
    <tr className={[alert.is_read ? "" : "unread", alert.is_urgent ? "urgent" : ""].join(" ").trim()}>
      <td dir="ltr">{formatTime(alert.timestamp)}</td>
      <td>
        <UrgentBadge alert={alert} /> {alertLabel(alert.type)}
      </td>
      <td>{alert.room_id || ""}</td>
      <td>{alert.message}</td>
      <td>{alert.outcome || ""}</td>
      <td>
        {alert.needs_response && (
          <>
            <button onClick={() => onRespond(alert.id, "keep_on")}>להשאיר פועל</button>{" "}
            <button onClick={() => onRespond(alert.id, "turn_off")}>לכבות עכשיו</button>{" "}
          </>
        )}
        {!alert.is_read && <button onClick={() => onRead(alert.id)}>סימון כנקרא</button>}
      </td>
    </tr>
  );
}

function AlertTable({ alerts, onRead, onRespond }) {
  if (alerts.length === 0) return <p>אין התראות.</p>;
  return (
    <table className="settings-table">
      <thead>
        <tr>
          <th>מתי</th>
          <th>סוג</th>
          <th>חדר</th>
          <th>מה קרה</th>
          <th>מה קרה בסוף</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        {alerts.map((a) => (
          <AlertRow key={a.id} alert={a} onRead={onRead} onRespond={onRespond} />
        ))}
      </tbody>
    </table>
  );
}

export default function AlertsPage() {
  const { version, markRead, respond } = useAlerts();
  const [alerts, setAlerts] = useState(null);
  const [error, setError] = useState("");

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

  if (alerts === null) return error ? <p className="error">{error}</p> : <p>טוענת...</p>;

  const evening = alerts.filter((a) => a.is_evening);
  const regular = alerts.filter((a) => !a.is_evening);

  return (
    <div>
      <h1>התראות</h1>
      {error && <p className="error">{error}</p>}
      <AlertTable alerts={regular} onRead={onRead} onRespond={onRespond} />
      <h2>התראות הערב</h2>
      <AlertTable alerts={evening} onRead={onRead} onRespond={onRespond} />
    </div>
  );
}
