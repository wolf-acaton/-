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

function roomState(room) {
  const allFaulty = room.acs.length > 0 && room.acs.every((ac) => ac.status === "faulty");
  const runningEmpty = room.presence === false && room.acs_running > 0;
  return { allFaulty, runningEmpty };
}

export function roomMatches(room, status) {
  const { allFaulty, runningEmpty } = roomState(room);
  switch (status) {
    case "on":
      return !allFaulty && !runningEmpty && room.acs_running > 0;
    case "empty":
      return !allFaulty && runningEmpty;
    case "fault":
      return allFaulty;
    case "off":
      return !allFaulty && !runningEmpty && room.acs_running === 0;
    case "stale":
      return room.sensors_stale;
    case "suspect":
    case "faulty":
      return room.acs.some((ac) => ac.status === status);
    case "check":
      return room.acs.some((ac) => ac.needs_check);
    default:
      return true;
  }
}

// כרטיס של חדר אחד במפת הקומות (#18, בעיצוב של #108). room: חדר כמו שהוא מגיע מ-useLiveRooms.
export default function RoomCard({ room }) {
  const { id, presence, temperature, sensors_stale, acs_running, acs } = room;
  const { allFaulty, runningEmpty } = roomState(room);

  let cardClass = "room-card";
  if (allFaulty) cardClass += " room-all-faulty";
  else if (runningEmpty) cardClass += " room-running-empty";
  else if (acs_running === 0) cardClass += " room-off";

  return (
    <Link to={`/rooms/${id}`} className={cardClass}>
      <div className="room-top">
        <h3>{roomTitle(room)}</h3>
        <span className="room-presence" title="נוכחות">
          {presence && <PersonIcon />}
          {presence === null ? "נוכחות לא ידועה" : presence ? "יש בנות" : "ריק"}
        </span>
      </div>

      <div className="room-temp">{temperature === null ? "–" : `${temperature.toFixed(1)}°`}</div>

      <div className="room-foot">
        <RoomStatus allFaulty={allFaulty} runningEmpty={runningEmpty} acsRunning={acs_running} />
        {/* פס קטן לכל מזגן: טורקיז דולק, אדום תקול, אפור כבוי */}
        <span className="ac-bars" aria-hidden="true">
          {acs.map((ac) => (
            <i key={ac.id} className={ac.status === "faulty" ? "bad" : ac.running ? "on" : ""} />
          ))}
        </span>
      </div>

      <ul className="room-acs">
        {acs.map((ac) => (
          <li key={ac.id}>
            <AcPower running={ac.running} /> <bdi>{ac.tag}</bdi>
            {acRole(ac)} {ac.status !== "ok" && <Mark type={ac.status} />}
            {ac.needs_check && <Mark type="check" />}
          </li>
        ))}
        {acs.length === 0 && <li>אין מזגנים</li>}
      </ul>

      {(allFaulty || runningEmpty || sensors_stale) && (
        <div className="room-marks">
          {allFaulty && <span className="mark mark-faulty">⛔ כל המזגנים תקולים</span>}
          {runningEmpty && <Mark type="running-empty" />}
          {sensors_stale && <Mark type="stale" />}
        </div>
      )}
    </Link>
  );
}

function PersonIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <circle cx="12" cy="8" r="3.5" />
      <path d="M5 20c0-3.6 3-6 7-6s7 2.4 7 6" />
    </svg>
  );
}

// מה קורה בחדר, במילה אחת עם נקודת צבע
function RoomStatus({ allFaulty, runningEmpty, acsRunning }) {
  if (allFaulty) return <span className="room-status st-fault">כל המזגנים תקולים</span>;
  if (runningEmpty) return <span className="room-status st-empty">דולק בחדר ריק</span>;
  if (acsRunning > 0) {
    return <span className="room-status st-on">{acsRunning === 1 ? "מזגן אחד פועל" : `${acsRunning} מזגנים פועלים`}</span>;
  }
  return <span className="room-status st-off">כבוי</span>;
}

// מקרא: מסביר את הצבעים ואת הסימונים של הכרטיס, עם אותם טקסטים וצבעים
export function Legend({ active, onSelect }) {
  const item = (status, content) => (
    <button
      type="button"
      className="legend-item"
      aria-pressed={active === status}
      onClick={() => onSelect(active === status ? null : status)}
    >
      {content}
    </button>
  );

  return (
    <div className="legend">
      {item("on", <span className="room-status st-on">פועל</span>)}
      {item("empty", <span className="room-status st-empty">דולק בחדר ריק</span>)}
      {item("fault", <span className="room-status st-fault">תקלה</span>)}
      {item("off", <span className="room-status st-off">כבוי</span>)}
      <span className="legend-sep" aria-hidden="true" />
      {item("suspect", <Mark type="suspect" />)}
      {item("faulty", <Mark type="faulty" />)}
      {item("check", <Mark type="check" />)}
      {item("stale", <Mark type="stale" />)}
    </div>
  );
}
