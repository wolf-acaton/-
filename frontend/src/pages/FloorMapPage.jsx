// מפת הקומות (אישיו #18, FR-01).
// החדרים מגיעים מהעדכון החי, והשרת כבר מסנן לכל משתמשת את מה שמותר לה לראות.

import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { apiGet } from "../api.js";
import { useLiveRooms } from "../live.js";
import { formatIls } from "../money.js";
import { useAuth } from "../useAuth.jsx";
import RoomCard, { Legend, roomMatches } from "../components/RoomCard.jsx";
import "./FloorMapPage.css";

const FLOORS_REFRESH_MS = 2000;
const FAULTS_REFRESH_MS = 30000;

// סיכום הקומות. כל 2 שניות בודקים אם חדרים השתנו, ורק אז טוענים שוב.
// הבקשות יוצאות אחת אחרי השנייה, ואם אחת נכשלה מנסים שוב.
function useFloors(rooms) {
  const [floors, setFloors] = useState(null);
  const needsLoad = useRef(true);

  useEffect(() => {
    needsLoad.current = true;
  }, [rooms]);

  useEffect(() => {
    let timer;
    let stopped = false;

    async function refresh() {
      if (needsLoad.current) {
        needsLoad.current = false;
        try {
          const data = await apiGet("/api/floors", { signal: AbortSignal.timeout(5000) });
          if (!stopped) setFloors(data);
        } catch {
          needsLoad.current = true;
        }
      }
      if (!stopped) timer = setTimeout(refresh, FLOORS_REFRESH_MS);
    }

    refresh();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, []);

  return floors;
}

// כמה תקלות פעילות יש (השרת מסנן למזכירה את השנתון שלה). null כשלא הצליח לטעון.
function useActiveFaults() {
  const [count, setCount] = useState(null);
  useEffect(() => {
    let alive = true;
    const load = () =>
      apiGet("/api/faults")
        .then((list) => alive && setCount(list.length))
        .catch(() => alive && setCount(null));
    load();
    const timer = setInterval(load, FAULTS_REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);
  return count;
}

function greeting(hour) {
  if (hour >= 5 && hour < 12) return "בוקר טוב";
  if (hour >= 12 && hour < 17) return "צהריים טובים";
  if (hour >= 17 && hour < 22) return "ערב טוב";
  return "לילה טוב";
}

// הבאנר בראש המסך (#108): ברכה, ו-4 מדדים מהנתונים האמיתיים של כל הקומות שמותר לראות
function Hero({ user, floors, faults }) {
  const sum = (key) => floors.reduce((total, floor) => total + floor[key], 0);
  const now = new Date();
  // לאדם: השם הפרטי ("יהודה"). להנהלה: השם המלא ("הנהלת הסמינר")
  const name = user?.name?.trim() ?? "";
  const first = user?.role === "management" ? name : name.split(/\s+/)[0];
  const day = now.toLocaleDateString("he-IL", { weekday: "long", day: "numeric", month: "long" });
  return (
    <section className="hero">
      <div>
        <h1>
          {greeting(now.getHours())}
          {first ? `, ${first}` : ""}
        </h1>
        <p>{day}</p>
      </div>
      <div className="hero-stats">
        <div className="hero-stat">
          <strong>{sum("acs_running")}</strong>
          <span>מזגנים דולקים</span>
        </div>
        <div className="hero-stat">
          <strong>{sum("occupied")}</strong>
          <span>חדרים עם נוכחות</span>
        </div>
        <div className="hero-stat">
          <strong>{sum("acs_running_in_empty_rooms")}</strong>
          <span>דולקים בחדרים ריקים</span>
        </div>
        <div className="hero-stat">
          <strong>{faults ?? "–"}</strong>
          <span>תקלות פעילות</span>
        </div>
      </div>
    </section>
  );
}

// המונה החי (אישיו #116): כמה המערכת חסכה היום, בכל הקומות שמותר לראות.
// מזגן שלא הוזן לו הספק מחושב לפי ההספק המשוער מההגדרות, וכתוב כמה כאלה יש.
function SavedMeter({ floors }) {
  const sum = (key) => floors.reduce((total, floor) => total + floor.saved_today[key], 0);
  const ils = sum("ils");
  const hours = sum("hours");
  const estimated = sum("acs_estimated");
  const { monitoring, default_power_kw: defaultPower } = floors[0] ?? {};
  const acs = (n) => (n === 1 ? "מזגן אחד" : `${n} מזגנים`);
  return (
    <p className={hours > 0 ? "saved-meter saving" : "saved-meter"}>
      {monitoring ? "היום המערכת הייתה חוסכת " : "היום המערכת חסכה "}
      <strong>{formatIls(ils)}</strong> ({hours.toLocaleString("he-IL", { maximumFractionDigits: 1 })} שעות מזגן)
      {estimated > 0 && ` (${acs(estimated)} לפי הספק משוער של ${defaultPower} kW)`}
    </p>
  );
}

export default function FloorMapPage() {
  const { token, user } = useAuth();
  const faults = useActiveFaults();
  const { rooms, connected } = useLiveRooms(token);
  const floors = useFloors(rooms);
  // הקומה נשמרת בכתובת, כדי שחזרה ממסך החדר תגיע לאותה קומה
  const [params, setParams] = useSearchParams();
  const [statusFilter, setStatusFilter] = useState(null);

  const selected = floors?.find((f) => String(f.floor) === params.get("floor")) ?? floors?.[0];
  const allRooms = Object.values(rooms);
  // הסיכום והחדרים מגיעים בנפרד, מחכים לשניהם
  const loading = floors === null || (floors.length > 0 && allRooms.length === 0);
  const floorRooms = allRooms
    .filter((r) => r.floor === selected?.floor)
    .filter((r) => roomMatches(r, statusFilter))
    .sort((a, b) => a.id.localeCompare(b.id, undefined, { numeric: true }));

  function floorName(floor) {
    // "חדרי מחשבים" רק כשכל החדרים בקומה הם חדרי מחשבים
    const onFloor = allRooms.filter((r) => r.floor === floor);
    const computers = onFloor.length > 0 && onFloor.every((r) => r.is_computer_room);
    return computers ? `קומה ${floor} – חדרי מחשבים` : `קומה ${floor}`;
  }

  return (
    <div className="floor-map">
      {floors?.length > 0 ? <Hero user={user} floors={floors} faults={faults} /> : <h1>מפת קומות</h1>}
      {!connected && (
        <p className="no-live" role="status">
          אין חיבור חי
        </p>
      )}
      {floors?.length === 0 && <p>אין חדרים להצגה</p>}
      {loading && <p>טוענת...</p>}
      {selected && !loading && (
        <>
          <SavedMeter floors={floors} />
          {floors.length > 1 && (
            <div className="floor-tabs">
              {floors.map(({ floor }) => (
                <button
                  key={floor}
                  type="button"
                  aria-pressed={floor === selected.floor}
                  onClick={() => {
                    setParams({ floor }, { replace: true });
                    setStatusFilter(null);
                  }}
                >
                  {floorName(floor)}
                </button>
              ))}
            </div>
          )}
          <div className="floor-head">
            <div>
              <h2>{floorName(selected.floor)}</h2>
              <p className="floor-summary">
                {selected.rooms} חדרים · {selected.occupied} עם נוכחות · {selected.acs_running} מזגנים דולקים ·{" "}
                {selected.acs_running_in_empty_rooms} בחדרים ריקים
              </p>
            </div>
            <Legend active={statusFilter} onSelect={setStatusFilter} />
          </div>
          <div className="room-grid">
            {floorRooms.map((room) => (
              <RoomCard key={room.id} room={room} />
            ))}
          </div>
          {statusFilter && floorRooms.length === 0 && <p className="legend-empty">אין מזגנים בסטטוס זה בקומה</p>}
        </>
      )}
    </div>
  );
}
