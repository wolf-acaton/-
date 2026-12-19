import { Link } from "react-router-dom";
import { usePolling } from "../usePolling.js";

// כרגע הדוח כולל רק את ההמלצה להחלפה (#47). שאר דוח התחזוקה: #48.
export default function MaintenanceReportPage() {
  const { data, error } = usePolling("/api/acs/replacements");

  return (
    <section>
      <h1>דוח תחזוקה</h1>
      <h2>מזגנים שמומלץ לשקול להחליף</h2>
      {error && <p className="error">{error}</p>}
      {!data && !error && <p>טוענת...</p>}
      {data && !data.is_active && <p>הכלל BR-16 כבוי, ולכן אין המלצות.</p>}
      {data?.is_active && data.price_missing && (
        <p>
          לא הוזן מחיר מזגן חדש, ולכן נבדק רק גיל המזגן. את המחיר מזינים במסך{" "}
          <Link to="/settings">כללים והגדרות</Link> (BR-16).
        </p>
      )}
      {data?.is_active && data.items.length === 0 && <p>אין מזגנים שמומלץ להחליף</p>}
      {data?.items.length > 0 && (
        <table className="journal">
          <thead>
            <tr>
              <th>תג</th>
              <th>חדר</th>
              <th>יצרן ודגם</th>
              <th>סיבה</th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((ac) => (
              <tr key={ac.tag}>
                <td>
                  <Link to={`/ac/${encodeURIComponent(ac.tag)}`}>
                    <bdi>{ac.tag}</bdi>
                  </Link>
                </td>
                <td>{ac.room_id}</td>
                <td>{[ac.manufacturer, ac.model].filter(Boolean).join(" ") || "–"}</td>
                <td>
                  {ac.reasons.map((reason) => (
                    <div key={reason}>{reason}</div>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
