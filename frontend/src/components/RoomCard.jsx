import { Link } from "react-router-dom";

const MARKS = {
  suspect: "חשד לתקלה",
  faulty: "תקול – בטיפול", // כך המזכירה רואה שהמערכת כבר יודעת על התקלה (#44)
  "running-empty": "⚠ מזגן דולק בחדר ריק",
  stale: "אין נתונים עדכניים",
  check: "פרטים לבדוק",
};

export function Mark({ type }) {
  return <span className={`mark mark-${type}`}>{MARKS[type]}</span>;
}

export function AcPower({ running }) {
  return <span className={running ? "ac-on" : "ac-off"}>{running ? "● דולק" : "○ כבוי"}</span>;
}

// "חדר 101", או לחדר בלי מספר: "תפוח (2C03)"
export function roomTitle(room) {
  return room.name ? `${room.name} (${room.id})` : `חדר ${room.id}`;
}

// ראשי / משני. במזגנים מהסקר זה עוד לא נקבע, ואז לא כותבים כלום
export function acRole(ac) {
  if (ac.is_main === null || ac.is_main === undefined) return "";
  return ac.is_main ? " (ראשי)" : " (משני)";
}

export function presenceText(presence) {
  if (presence === null) return "לא ידוע";
  return presence ? "יש" : "אין";
}

export function temperatureText(temperature) {
  return temperature === null ? "לא ידוע" : `${temperature.toFixed(1)}°`;
}

// כרטיס של חדר אחד במפת הקומות. room: חדר כמו שהוא מגיע מ-useLiveRooms.
export default function RoomCard({ room }) {
  const { id, presence, temperature, sensors_stale, acs_running, acs } = room;
  const allFaulty = acs.length > 0 && acs.every((ac) => ac.status === "faulty");
  const runningEmpty = presence === false && acs_running > 0;

  let cardClass = "room-card";
  if (allFaulty) cardClass += " room-all-faulty";
  else if (runningEmpty) cardClass += " room-running-empty";

  return (
    <Link to={`/rooms/${id}`} className={cardClass}>
      <h3>{roomTitle(room)}</h3>
      <div>נוכחות: {presenceText(presence)}</div>
      <div>טמפרטורה: {temperatureText(temperature)}</div>

      <ul className="room-acs">
        {acs.map((ac) => (
          <li key={ac.id}>
            <AcPower running={ac.running} /> <bdi>{ac.tag}</bdi>{acRole(ac)}{" "}
            {ac.status !== "ok" && <Mark type={ac.status} />}
            {ac.needs_check && <Mark type="check" />}
          </li>
        ))}
        {acs.length === 0 && <li>אין מזגנים</li>}
      </ul>

      {allFaulty && <div className="mark mark-faulty">⛔ כל המזגנים תקולים</div>}
      {runningEmpty && <Mark type="running-empty" />}
      {sensors_stale && <Mark type="stale" />}
    </Link>
  );
}

// מקרא: מסביר את הסימונים של הכרטיס, עם אותם טקסטים וצבעים
export function Legend() {
  return (
    <div className="legend">
      <strong>מקרא:</strong>
      <AcPower running />
      <AcPower running={false} />
      <Mark type="running-empty" />
      <Mark type="suspect" />
      <Mark type="faulty" />
      <Mark type="check" />
      <span className="legend-all-faulty">כרטיס אדום: כל המזגנים בחדר תקולים</span>
      <Mark type="stale" />
    </div>
  );
}
