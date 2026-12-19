import { Link } from "react-router-dom";
import { usePolling } from "../usePolling.js";
import "./MaintenanceReportPage.css";

// דוח התחזוקה: המדדים של חלק ב' באפיון (#48, החישוב ב-backend/maintenance_report.py),
// והמזגנים שמומלץ להחליף (#47). לקריאה בלבד, לאב הבית ולהנהלה.

function percent(value) {
  return value === null || value === undefined ? "–" : `${value.toLocaleString("he-IL")}%`;
}

function duration(hours) {
  if (hours === null || hours === undefined) return "–";
  if (hours < 24) return `${Math.round(hours)} שעות`;
  return `${(hours / 24).toLocaleString("he-IL", { maximumFractionDigits: 1 })} ימים`;
}

function monthName(month) {
  return new Date(`${month}-01T00:00`).toLocaleDateString("he-IL", { month: "long", year: "numeric" });
}

function Metric({ title, value, detail, target }) {
  return (
    <div className="metric">
      <div className="metric-title">{title}</div>
      <div className="metric-value">{value}</div>
      {detail && <div className="metric-detail">{detail}</div>}
      {target && <div className="metric-target">יעד: {target}</div>}
    </div>
  );
}

function Metrics({ report }) {
  const { faults, repairs, acs, cleanings, replacements } = report;
  return (
    <div className="metrics">
      <Metric
        title="תקלות שנרשמו"
        value={faults.total}
        detail={`${faults.ac} במזגנים, ${faults.sensor} בחיישנים`}
        target="100% מהתקלות"
      />
      <Metric
        title="תקלות שהמערכת גילתה לבד"
        value={percent(faults.auto_percent)}
        detail={`${faults.auto} מתוך ${faults.total}`}
        target="רוב התקלות"
      />
      <Metric
        title="זמן ממוצע עד תיקון"
        value={duration(repairs.avg_hours)}
        detail={`${repairs.fixed} תקלות שתוקנו`}
        target="יורד מחודש לחודש"
      />
      <Metric
        title="תיקונים שהצליחו בפעם הראשונה"
        value={percent(repairs.first_time_percent)}
        detail={`${repairs.first_time} מתוך ${repairs.fixed}`}
        target="עולה מחודש לחודש"
      />
      <Metric
        title="מזגנים עם היסטוריית תיקונים"
        value={acs.with_repairs}
        detail={`מתוך ${acs.total} מזגנים`}
      />
      <Metric
        title="ניקויים שבוצעו בזמן"
        value={percent(cleanings.on_time_percent)}
        detail={`${cleanings.on_time} מתוך ${cleanings.total}, לפני ${cleanings.limit_hours} שעות עבודה`}
        target="90% לפחות"
      />
      <Metric
        title="המלצות החלפה"
        value={replacements.is_active ? replacements.count : "–"}
        detail={replacements.is_active ? "פירוט בטבלה למטה" : "הכלל BR-16 כבוי"}
      />
    </div>
  );
}

function ByMonth({ months }) {
  if (months.length === 0) return <p>עוד אין תקלות שתוקנו.</p>;
  return (
    <table className="journal">
      <thead>
        <tr>
          <th>חודש</th>
          <th>תקלות שתוקנו</th>
          <th>זמן ממוצע עד תיקון</th>
          <th>הצליחו בפעם הראשונה</th>
        </tr>
      </thead>
      <tbody>
        {months.map((m) => (
          <tr key={m.month}>
            <td>{monthName(m.month)}</td>
            <td>{m.fixed}</td>
            <td>{duration(m.avg_hours)}</td>
            <td>{percent(m.first_time_percent)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function MaintenanceReportPage() {
  const { data, error } = usePolling("/api/acs/replacements");
  const { data: report, error: reportError } = usePolling("/api/reports/maintenance");

  return (
    <section>
      <h1>דוח תחזוקה</h1>
      {reportError && <p className="error">{reportError}</p>}
      {!report && !reportError && <p>טוענת...</p>}
      {report && (
        <>
          <Metrics report={report} />
          <h2>לפי חודש</h2>
          <p className="metric-detail">לפי החודש שבו התקלה נסגרה. "התראת שווא" לא נספרת כאן.</p>
          <ByMonth months={report.by_month} />
        </>
      )}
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
