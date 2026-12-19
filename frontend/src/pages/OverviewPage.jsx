// תצוגת מזכירה והנהלה (אישיו #44, FR-23): תמונת מצב לקריאה בלבד.
// השרת מסנן: מזכירה מקבלת רק את הקומה ואת התקלות של השנתון שלה, ההנהלה מקבלת הכול.

import { Link } from "react-router-dom";
import { UrgentBadge, alertLabel } from "../alerts.jsx";
import { useAuth } from "../useAuth.jsx";
import { usePolling } from "../usePolling.js";
import { Place, Status, formatTime } from "./FaultsPage.jsx";
import "./FaultsPage.css";

const FAULT_UPDATES = ["fault_suspect", "room_all_faulty", "fault_closed"];
const MAX_UPDATES = 10;

function Loaded({ source, children }) {
  return (
    <>
      {source.error && (
        <p className="error" role="alert">
          {source.error}
        </p>
      )}
      {!source.data && !source.error && <p>טוענת...</p>}
      {source.data && children(source.data)}
    </>
  );
}

function FloorsTable({ floors }) {
  if (floors.length === 0) return <p>אין חדרים להצגה</p>;
  return (
    <table className="faults-table">
      <thead>
        <tr>
          <th>קומה</th>
          <th>חדרים</th>
          <th>חדרים עם נוכחות</th>
          <th>מזגנים דולקים</th>
          <th>מתוכם בחדרים ריקים</th>
        </tr>
      </thead>
      <tbody>
        {floors.map((f) => (
          <tr key={f.floor}>
            <td>
              <Link to={`/?floor=${f.floor}`}>קומה {f.floor}</Link>
            </td>
            <td>{f.rooms}</td>
            <td>{f.occupied}</td>
            <td>{f.acs_running}</td>
            <td>{f.acs_running_in_empty_rooms}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function FaultsTable({ faults }) {
  if (faults.length === 0) return <p>אין תקלות פעילות</p>;
  return (
    <table className="faults-table">
      <thead>
        <tr>
          <th>סטטוס</th>
          <th>מיקום</th>
          <th>תיאור</th>
          <th>נפתחה</th>
          <th>עודכנה</th>
        </tr>
      </thead>
      <tbody>
        {faults.map((fault) => (
          <tr key={fault.id} className={fault.overdue ? "fault-overdue" : undefined}>
            <td>
              <Status fault={fault} />
            </td>
            <td>
              <Place fault={fault} />
            </td>
            <td className="fault-description">{fault.description}</td>
            <td>{formatTime(fault.opened_at)}</td>
            <td>{formatTime(fault.updated_at)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// מה שהמזכירה קיבלה על תקלות: חשד חדש, ותקלה שנסגרה
function FaultUpdates() {
  const alerts = usePolling("/api/alerts?limit=200");
  return (
    <>
      <h2>עדכונים אחרונים על תקלות</h2>
      <Loaded source={alerts}>
        {(list) => {
          const updates = list.filter((a) => FAULT_UPDATES.includes(a.type)).slice(0, MAX_UPDATES);
          if (updates.length === 0) return <p>אין עדכונים</p>;
          return (
            <ul>
              {updates.map((a) => (
                <li key={a.id}>
                  {formatTime(a.timestamp)} – <UrgentBadge alert={a} /> <strong>{alertLabel(a.type)}</strong>: {a.message}
                </li>
              ))}
            </ul>
          );
        }}
      </Loaded>
    </>
  );
}

export default function OverviewPage() {
  const { user } = useAuth();
  const isSecretary = user.role === "secretary";
  const floors = usePolling("/api/floors");
  const faults = usePolling("/api/faults?limit=1000");

  return (
    <div>
      <h1>{isSecretary ? "השנתון שלי" : "תמונת מצב של הבניין"}</h1>
      <p>לקריאה בלבד. המזגנים והתקלות מתעדכנים כאן כל חצי דקה.</p>

      <h2>מזגנים</h2>
      <Loaded source={floors}>{(list) => <FloorsTable floors={list} />}</Loaded>

      <h2>תקלות פעילות{faults.data && ` (${faults.data.length})`}</h2>
      <Loaded source={faults}>{(list) => <FaultsTable faults={list} />}</Loaded>

      {isSecretary && <FaultUpdates />}
    </div>
  );
}
