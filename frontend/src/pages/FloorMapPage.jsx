// מפת הקומות (אישיו #18, FR-01).
// החדרים מגיעים מהעדכון החי, והשרת כבר מסנן לכל משתמשת את מה שמותר לה לראות.

import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { apiGet } from "../api.js";
import { useLiveRooms } from "../live.js";
import { formatIls } from "../money.js";
import { useAuth } from "../useAuth.jsx";
import RoomCard, { Legend } from "../components/RoomCard.jsx";
import "./FloorMapPage.css";

const FLOORS_REFRESH_MS = 2000;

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

// המונה החי (אישיו #31, FR-30): כמה ₪ לשעה עולים עכשיו מזגנים בחדרים ריקים, בכל הקומות שמותר לראות.
function WasteMeter({ floors }) {
  const sum = (key) => floors.reduce((total, floor) => total + floor[key], 0);
  const acs = sum("acs_running_in_empty_rooms");
  const withoutPower = sum("empty_rooms_acs_without_power");
  return (
    <p className={acs > 0 ? "waste-meter wasting" : "waste-meter"}>
      {acs > 0 ? (
        <>
          עכשיו מתבזבזים <strong>{formatIls(sum("empty_rooms_cost_per_hour"))} לשעה</strong> על{" "}
          {acs === 1 ? "מזגן אחד שדולק בחדר ריק" : `${acs} מזגנים שדולקים בחדרים ריקים`}
          {withoutPower > 0 &&
            ` (ל-${withoutPower === 1 ? "מזגן אחד" : `${withoutPower} מזגנים`} מהם לא הוזן הספק, ולכן הם לא בסכום)`}
        </>
      ) : (
        "אין עכשיו מזגנים דולקים בחדרים ריקים"
      )}
    </p>
  );
}

export default function FloorMapPage() {
  const { token } = useAuth();
  const { rooms, connected } = useLiveRooms(token);
  const floors = useFloors(rooms);
  // הקומה נשמרת בכתובת, כדי שחזרה ממסך החדר תגיע לאותה קומה
  const [params, setParams] = useSearchParams();

  const selected = floors?.find((f) => String(f.floor) === params.get("floor")) ?? floors?.[0];
  const allRooms = Object.values(rooms);
  // הסיכום והחדרים מגיעים בנפרד, מחכים לשניהם
  const loading = floors === null || (floors.length > 0 && allRooms.length === 0);
  const floorRooms = allRooms
    .filter((r) => r.floor === selected?.floor)
    .sort((a, b) => a.id.localeCompare(b.id, undefined, { numeric: true }));

  function floorName(floor) {
    // "חדרי מחשבים" רק כשכל החדרים בקומה הם חדרי מחשבים
    const onFloor = allRooms.filter((r) => r.floor === floor);
    const computers = onFloor.length > 0 && onFloor.every((r) => r.is_computer_room);
    return computers ? `קומה ${floor} – חדרי מחשבים` : `קומה ${floor}`;
  }

  return (
    <div>
      <h1>מפת קומות</h1>
      {!connected && (
        <p className="no-live" role="status">
          אין חיבור חי
        </p>
      )}
      {floors?.length === 0 && <p>אין חדרים להצגה</p>}
      {loading && <p>טוענת...</p>}
      {selected && !loading && (
        <>
          <WasteMeter floors={floors} />
          {floors.length > 1 && (
            <div className="floor-tabs">
              {floors.map(({ floor }) => (
                <button
                  key={floor}
                  type="button"
                  aria-pressed={floor === selected.floor}
                  onClick={() => setParams({ floor }, { replace: true })}
                >
                  {floorName(floor)}
                </button>
              ))}
            </div>
          )}
          <h2>{floorName(selected.floor)}</h2>
          <p>
            חדרים: {selected.rooms} | חדרים עם נוכחות: {selected.occupied} | מזגנים דולקים:{" "}
            {selected.acs_running} | מתוכם בחדרים ריקים: {selected.acs_running_in_empty_rooms}
          </p>
          <Legend />
          <div className="room-grid">
            {floorRooms.map((room) => (
              <RoomCard key={room.id} room={room} />
            ))}
          </div>
        </>
      )}
    </div>
  );
}
