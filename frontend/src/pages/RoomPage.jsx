// מסך החדר (אישיו #24, FR-02 ו-FR-11): מצב חי, שליטה במזגנים, שיעורי היום והיומן.

import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { apiGet } from "../api.js";
import { errorText } from "../errorText.js";
import { useLiveRooms } from "../live.js";
import { useAuth } from "../useAuth.jsx";
import AcControl from "../components/AcControl.jsx";
import { Mark, presenceText, roomTitle, temperatureText } from "../components/RoomCard.jsx";
import "./FloorMapPage.css"; // הסימונים המשותפים עם המפה
import "./RoomPage.css";

// טוענת מהשרת, ושוב בכל פעם ש-version משתנה. הנתונים הקודמים נשארים עד שהחדשים מגיעים.
function useLoad(path, version) {
  const [state, setState] = useState({ data: null, error: null });

  useEffect(() => {
    let cancelled = false;
    apiGet(path)
      .then((data) => {
        if (!cancelled) setState({ data, error: null });
      })
      .catch((error) => {
        if (!cancelled) setState((prev) => ({ ...prev, error }));
      });
    return () => {
      cancelled = true;
    };
  }, [path, version]);

  return state;
}

function nowText() {
  const now = new Date();
  return `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
}

function Lessons({ roomId, version }) {
  const { data: lessons, error } = useLoad(`/api/rooms/${roomId}/lessons`, version);
  const now = nowText();
  return (
    <section className="room-panel">
      <h2>שיעורי היום</h2>
      {error && <p className="error">{errorText(error)}</p>}
      {lessons?.length === 0 && <p className="room-empty">אין שיעורים היום</p>}
      {lessons?.length > 0 && (
        <ul className="lessons">
          {lessons.map((lesson) => {
            const current = !lesson.is_cancelled && lesson.start_time <= now && now < lesson.end_time;
            const past = !current && lesson.end_time <= now;
            const classes = [lesson.is_cancelled && "lesson-cancelled", current && "lesson-now", past && "lesson-past"]
              .filter(Boolean)
              .join(" ");
            return (
              <li key={lesson.id} className={classes || undefined}>
                <bdi className="lesson-time">
                  {lesson.start_time}–{lesson.end_time}
                </bdi>
                <span>{lesson.subject}</span>
                {current && <span className="lesson-tag">עכשיו</span>}
                {lesson.is_cancelled && <span className="lesson-tag">בוטל</span>}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

// "2026-12-17T08:42:00" -> "17/12 08:42"
function timeText(timestamp) {
  const [date, time] = timestamp.split("T");
  const [, month, day] = date.split("-");
  return `${day}/${month} ${time.slice(0, 5)}`;
}

function Journal({ room, version }) {
  const { data: decisions, error } = useLoad(`/api/decisions?room_id=${room.id}&limit=50`, version);
  const tags = Object.fromEntries(room.acs.map((ac) => [ac.id, ac.tag]));
  return (
    <section className="room-panel">
      <h2>יומן החדר</h2>
      {error && <p className="error">{errorText(error)}</p>}
      {decisions?.length === 0 && <p className="room-empty">עוד לא נרשמו פעולות בחדר הזה</p>}
      {decisions?.length > 0 && (
        <ul className="journal">
          {decisions.map((d) => (
            <li key={d.id}>
              <p className="journal-what">
                <bdi>{tags[d.ac_id] ?? d.ac_id}</bdi> {d.action_text}
              </p>
              <p className="journal-why">
                <bdi>{timeText(d.timestamp)}</bdi> · {d.reason} · {d.source_text}
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Room({ id }) {
  const { token } = useAuth();
  const { rooms, connected } = useLiveRooms(token);
  // הטעינה הראשונה אומרת גם אם החדר לא קיים או שאין הרשאה. אחר כך המצב מגיע מהעדכון החי
  const { data, error } = useLoad(`/api/rooms/${encodeURIComponent(id)}`);
  const [commandsSent, setCommandsSent] = useState(0);
  const room = Object.hasOwn(rooms, id) ? rooms[id] : data;

  if (!room) {
    return (
      <div>
        <Link to="/">חזרה למפת הקומות</Link>
        {error ? <h1>{errorText(error)}</h1> : <p>טוענת...</p>}
      </div>
    );
  }

  // היומן נטען שוב אחרי פקודה, כשמזגן השתנה (למשל בשלט) וכשהחיבור חוזר
  const acsState = room.acs.map((ac) => [ac.is_on, ac.power_connected]);
  const journalVersion = JSON.stringify([connected, commandsSent, acsState]);
  // השיעורים נטענים שוב כשהחיבור חוזר וכשמתחיל יום חדש
  const lessonsVersion = `${connected} ${new Date().toDateString()}`;
  const runningCount = room.acs.filter((ac) => ac.running && ac.power_connected !== false).length;

  return (
    <div className="room-page">
      <Link className="room-back" to={`/?floor=${room.floor}`}>
        מפת קומות / קומה {room.floor}
      </Link>

      <section className="hero">
        <div>
          <h1>{roomTitle(room)}</h1>
          <p>
            קומה {room.floor} · {room.acs.length === 1 ? "מזגן אחד" : `${room.acs.length} מזגנים`}
          </p>
          {room.sensors_stale && <Mark type="stale" />}
        </div>
        <div className="hero-stats">
          <div className="hero-stat">
            <strong>{temperatureText(room.temperature)}</strong>
            <span>טמפרטורה</span>
          </div>
          <div className="hero-stat">
            <strong>{presenceText(room.presence)}</strong>
            <span>נוכחות</span>
          </div>
          <div className="hero-stat">
            <strong>
              <bdi>
                {runningCount}/{room.acs.length}
              </bdi>
            </strong>
            <span>דולקים</span>
          </div>
        </div>
      </section>

      {!connected && (
        <p className="no-live" role="status">
          אין חיבור חי
        </p>
      )}

      <section>
        <h2>מזגנים</h2>
        {room.acs.length === 0 && <p className="room-empty">אין מזגנים</p>}
        <div className="ac-cards">
          {room.acs.map((ac) => (
            <AcControl
              key={ac.id}
              ac={ac}
              canControl={room.can_control}
              onCommand={() => setCommandsSent((n) => n + 1)}
            />
          ))}
        </div>
      </section>

      <div className="room-panels">
        <Lessons roomId={room.id} version={lessonsVersion} />
        <Journal room={room} version={journalVersion} />
      </div>
    </div>
  );
}

export default function RoomPage() {
  const { id } = useParams();
  return <Room key={id} id={id} />; // חדר אחר = מסך חדש, בלי נתונים של החדר הקודם
}
