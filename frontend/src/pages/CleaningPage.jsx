// רשימת "לניקוי" (אישיו #36, FR-24, BR-15). החישוב כולו בשרת: backend/cleaning.py.
// כולן צופות (השרת מסנן למזכירה את השנתון שלה), רק אב הבית לוחץ "נוקה": השרת אומר את זה ב-can_mark.

import { useState } from "react";
import { Link } from "react-router-dom";
import { apiPost } from "../api.js";
import { errorText } from "../errorText.js";
import { usePolling } from "../usePolling.js";
import "./FaultsPage.css";

function hours(value) {
  return value.toLocaleString("he-IL", { maximumFractionDigits: 0 });
}

function formatDate(day) {
  return day ? new Date(`${day}T00:00`).toLocaleDateString("he-IL") : "אין רישום";
}

function CleaningRow({ ac, canMark, reload }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function cleaned() {
    setBusy(true);
    setError("");
    try {
      await apiPost(`/api/cleaning/${encodeURIComponent(ac.tag)}`, {});
      await reload(); // המזגן יוצא מהרשימה
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr className={ac.over_by >= 100 ? "fault-overdue" : undefined}>
      <td>
        <Link to={`/ac/${encodeURIComponent(ac.tag)}`}>
          <bdi>{ac.tag}</bdi>
        </Link>
      </td>
      <td>
        <Link to={`/rooms/${ac.room_id}`}>חדר {ac.room_id}</Link>
        {ac.position_in_room && <div>{ac.position_in_room}</div>}
      </td>
      <td>
        <strong>
          <bdi dir="ltr">{hours(ac.hours_since_cleaning)}</bdi>
        </strong>
        {ac.over_by > 0 && <div>{hours(ac.over_by)} מעל הסף</div>}
      </td>
      <td>{formatDate(ac.last_cleaning)}</td>
      {canMark && (
        <td>
          <button type="button" disabled={busy} onClick={cleaned}>
            {busy ? "שומר..." : "נוקה"}
          </button>
          {error && (
            <div className="error" role="alert">
              {error}
            </div>
          )}
        </td>
      )}
    </tr>
  );
}

export default function CleaningPage() {
  const { data, error, reload } = usePolling("/api/cleaning");
  const canMark = Boolean(data?.can_mark);

  return (
    <div>
      <h1>לניקוי</h1>
      {data && !data.is_active && <p>הכלל "תזכורת ניקוי" (BR-15) כבוי במסך "כללים והגדרות".</p>}
      {data?.is_active && (
        <p>
          מזגן נכנס לרשימה אחרי <bdi dir="ltr">{hours(data.every_work_hours)}</bdi> שעות עבודה מאז הניקוי
          האחרון, כולל זמן שהודלק בשלט. הדחוף ביותר למעלה.
          {!canMark && " צפייה בלבד. רק אב הבית רושם ניקוי."}
        </p>
      )}

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!data && !error && <p>טוענת...</p>}
      {data?.is_active && data.acs.length === 0 && <p>אין מזגנים שצריך לנקות</p>}
      {data?.acs.length > 0 && (
        <table className="faults-table">
          <thead>
            <tr>
              <th>מזגן</th>
              <th>מיקום</th>
              <th>שעות מאז הניקוי</th>
              <th>ניקוי אחרון</th>
              {canMark && <th>פעולה</th>}
            </tr>
          </thead>
          <tbody>
            {data.acs.map((ac) => (
              <CleaningRow key={ac.ac_id} ac={ac} canMark={canMark} reload={reload} />
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
