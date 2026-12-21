// תצוגת מזכירה והנהלה (אישיו #44, FR-23, עיצוב #108): תמונת מצב לקריאה בלבד.
// השרת מסנן: מזכירה מקבלת רק את הקומה ואת התקלות של השנתון שלה, ההנהלה מקבלת הכול.

import { Link } from "react-router-dom";
import { UrgentBadge, alertLabel } from "../alerts.jsx";
import { useAuth } from "../useAuth.jsx";
import { usePolling } from "../usePolling.js";
import { Status, Title, formatTime } from "./FaultsPage.jsx";
import "./FaultsPage.css";
import "./FloorMapPage.css"; // הבאנר
import "./OverviewPage.css";

const FAULT_UPDATES = ["fault_suspect", "room_all_faulty", "fault_closed"];
const MAX_UPDATES = 10;
const MAX_FAULTS = 5; // השאר במסך התקלות. השרת מחזיר קודם את מה שלא טופל בזמן

function Loaded({ source, children }) {
  return (
    <>
      {source.error && (
        <div className="overview-error" role="alert">
          <span>{source.error}</span>
          <button type="button" className="sm" onClick={source.reload}>
            ניסיון חוזר
          </button>
        </div>
      )}
      {!source.data && !source.error && <p className="overview-empty">טוענת...</p>}
      {source.data && children(source.data)}
    </>
  );
}

function Stat({ value, label }) {
  return (
    <div className="hero-stat">
      <strong>{value ?? "–"}</strong>
      <span>{label}</span>
    </div>
  );
}

function Hero({ title, floors, faults }) {
  const sum = (key) => floors?.reduce((total, floor) => total + floor[key], 0);
  return (
    <section className="hero">
      <div>
        <h1>{title}</h1>
        <p>לקריאה בלבד · מתעדכן כל חצי דקה</p>
      </div>
      <div className="hero-stats">
        <Stat value={floors && <bdi dir="ltr">{`${sum("occupied")}/${sum("rooms")}`}</bdi>} label="חדרים עם נוכחות" />
        <Stat value={sum("acs_running")} label="מזגנים דולקים" />
        <Stat value={sum("acs_running_in_empty_rooms")} label="דולקים בחדרים ריקים" />
        <Stat value={faults?.length} label="תקלות פעילות" />
      </div>
    </section>
  );
}

function FloorCards({ floors }) {
  if (floors.length === 0) return <p className="overview-empty">אין חדרים להצגה</p>;
  return (
    <div className="overview-floors">
      {floors.map((f) => (
        <Link key={f.floor} to={`/?floor=${f.floor}`} className="overview-floor">
          <h3>קומה {f.floor}</h3>
          <p>
            {f.occupied} מתוך {f.rooms} חדרים עם נוכחות
          </p>
          <div className="overview-bar" aria-hidden="true">
            <i style={{ width: `${f.rooms ? Math.round((f.occupied / f.rooms) * 100) : 0}%` }} />
          </div>
          <div className="overview-row">
            <span>מזגנים דולקים</span>
            <strong>{f.acs_running}</strong>
          </div>
          <div className={f.acs_running_in_empty_rooms > 0 ? "overview-row overview-waste" : "overview-row"}>
            <span>בחדרים ריקים</span>
            <strong>{f.acs_running_in_empty_rooms}</strong>
          </div>
        </Link>
      ))}
    </div>
  );
}

function FaultList({ faults }) {
  if (faults.length === 0) return <p className="overview-empty">אין תקלות פעילות</p>;
  return (
    <ul className="overview-list">
      {faults.slice(0, MAX_FAULTS).map((fault) => (
        <li key={fault.id}>
          <div className="overview-fault">
            <div className="overview-fault-title">
              <Title fault={fault} />
            </div>
            <div className="fault-description">{fault.description}</div>
            <div className="fault-sub">
              נפתחה <bdi>{formatTime(fault.opened_at)}</bdi>
            </div>
          </div>
          <Status fault={fault} />
        </li>
      ))}
    </ul>
  );
}

// מה שהמזכירה קיבלה על תקלות: חשד חדש, ותקלה שנסגרה
function FaultUpdates() {
  const alerts = usePolling("/api/alerts?limit=200");
  return (
    <section className="overview-card">
      <h2>עדכונים אחרונים על תקלות</h2>
      <Loaded source={alerts}>
        {(list) => {
          const updates = list.filter((a) => FAULT_UPDATES.includes(a.type)).slice(0, MAX_UPDATES);
          if (updates.length === 0) return <p className="overview-empty">אין עדכונים</p>;
          return (
            <ul className="overview-list">
              {updates.map((a) => (
                <li key={a.id}>
                  <div className="overview-fault">
                    <div className="overview-fault-title">
                      {alertLabel(a.type)} <UrgentBadge alert={a} />
                    </div>
                    <div className="fault-description">{a.message}</div>
                    <div className="fault-sub">
                      <bdi>{formatTime(a.timestamp)}</bdi>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          );
        }}
      </Loaded>
    </section>
  );
}

export default function OverviewPage() {
  const { user } = useAuth();
  const isSecretary = user.role === "secretary";
  const floors = usePolling("/api/floors");
  const faults = usePolling("/api/faults?limit=1000");

  return (
    <div className="overview">
      <Hero title={isSecretary ? "השנתון שלי" : "תמונת מצב של הבניין"} floors={floors.data} faults={faults.data} />

      <Loaded source={floors}>{(list) => <FloorCards floors={list} />}</Loaded>

      <section className="overview-card">
        <div className="overview-head">
          <h2>תקלות פעילות</h2>
          <Link to="/faults">{faults.data?.length > MAX_FAULTS ? `לכל ${faults.data.length} התקלות` : "למסך התקלות"}</Link>
        </div>
        <Loaded source={faults}>{(list) => <FaultList faults={list} />}</Loaded>
      </section>

      {isSecretary && <FaultUpdates />}
    </div>
  );
}
