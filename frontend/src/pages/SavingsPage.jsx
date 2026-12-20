// דוח החיסכון (אישיו #31, FR-16). החישוב כולו בשרת: backend/savings.py.

import { useEffect, useState } from "react";
import { apiGet } from "../api.js";
import { errorText } from "../errorText.js";
import { formatIls } from "../money.js";
import "./SavingsPage.css";

// למה עוד אין תוצאה
const STATUS_TEXT = {
  no_baseline:
    'עוד אין למה להשוות. אב הבית מפעיל "מעקב בלבד" במסך "כללים והגדרות" (מומלץ לשבוע), והדוח ישווה אליו. צריך לפחות יום מלא אחד.',
  monitoring: 'מצב "מעקב בלבד" פעיל עכשיו. החיסכון יופיע אחרי שהמעקב ייגמר ויעבור יום מלא אחד.',
  waiting: "המעקב הסתיים. החיסכון יופיע אחרי יום מלא אחד עם נתונים מהחיישנים.",
};

function number(value) {
  return value.toLocaleString("he-IL", { maximumFractionDigits: 1 });
}

function formatDate(day) {
  return new Date(`${day}T00:00`).toLocaleDateString("he-IL");
}

function Period({ title, side }) {
  return (
    <tr>
      <th scope="row">{title}</th>
      <td>
        {formatDate(side.from)} עד {formatDate(side.to)} ({side.days === 1 ? "יום אחד" : `${side.days} ימים`})
      </td>
      <td>{number(side.hours_per_day)}</td>
    </tr>
  );
}

function Saved({ title, value }) {
  return (
    <tr>
      <th scope="row">{title}</th>
      <td>
        <bdi dir="ltr">{number(value.hours)}</bdi>
      </td>
      <td>
        <bdi dir="ltr">{number(value.kwh)}</bdi>
      </td>
      <td>
        <strong>{formatIls(value.ils)}</strong>
      </td>
    </tr>
  );
}

function Report({ report }) {
  const { baseline, current, saved, one_ac: oneAc } = report;
  return (
    <>
      {STATUS_TEXT[report.status] && <p role="status">{STATUS_TEXT[report.status]}</p>}

      {saved && (
        <>
          <h2>כמה נחסך{current.days === 7 && " בשבוע האחרון"}</h2>
          <table className="savings-table">
            <thead>
              <tr>
                <th>ממה</th>
                <th>שעות מזגן</th>
                <th>קוט"ש</th>
                <th>חיסכון</th>
              </tr>
            </thead>
            <tbody>
              <Saved title="מזגנים בחדרים ריקים" value={saved} />
              <Saved title="מזגן אחד מספיק" value={oneAc} />
            </tbody>
          </table>
          {saved.hours < 0 && (
            <p className="error">אין חיסכון: המזגנים פעלו בחדרים ריקים יותר מאשר בתקופת המעקב.</p>
          )}
          {oneAc.hours === 0 && <p>הכלל "מזגן אחד מספיק" עוד לא כיבה מזגן בתקופה הזאת.</p>}
        </>
      )}

      {baseline && (
        <>
          <h2>שעות מזגן בחדרים ריקים, ביום ממוצע</h2>
          <table className="savings-table">
            <thead>
              <tr>
                <th>תקופה</th>
                <th>תאריכים</th>
                <th>שעות ביום</th>
              </tr>
            </thead>
            <tbody>
              <Period title="מעקב בלבד" side={baseline} />
              {current && <Period title="אחרי המעקב" side={current} />}
            </tbody>
          </table>
          {saved?.percent > 0 && <p>ירידה של {saved.percent}%.</p>}
        </>
      )}

      <p className="savings-note">
        מחיר קוט"ש: {formatIls(report.kwh_price)} (משנים במסך "כללים והגדרות").
        {saved && (
          <>
            {" "}
            הושוו {report.acs_compared} מתוך {report.acs_total} מזגנים, אלה שיש עליהם נתונים משתי התקופות. נספרים רק ימים
            מלאים: עד 7 הימים האחרונים מול עד 7 הימים האחרונים של המעקב.
          </>
        )}
        {report.acs_estimated_power > 0 && (
          <>
            {" "}
            {report.acs_estimated_power === 1 ? "מזגן אחד חושב" : `${report.acs_estimated_power} מזגנים חושבו`} לפי
            הספק משוער של {report.default_power_kw} kW, כי לא הוזן להם הספק (מעדכנים בכרטיס המזגן).
          </>
        )}
      </p>
    </>
  );
}

export default function SavingsPage() {
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    apiGet("/api/savings")
      .then((data) => {
        if (!cancelled) setReport(data);
      })
      .catch((e) => {
        if (!cancelled) setError(errorText(e));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div>
      <h1>דוח חיסכון</h1>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!report && !error && <p>טוענת...</p>}
      {report && <Report report={report} />}
    </div>
  );
}
