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

function Lessons({ roomId, version }) {
  const { data: lessons, error } = useLoad(`/api/rooms/${roomId}/lessons`, version);
  return (
    <section>
      <h2>שיעורי היום</h2>
      {error && <p className="error">{errorText(error)}</p>}
      {lessons?.length === 0 && <p>אין שיעורים היום</p>}
      {lessons?.length > 0 && (
        <ul className="lessons">
          {lessons.map((lesson) => (
            <li key={lesson.id} className={lesson.is_cancelled ? "lesson-cancelled" : undefined}>
              <bdi>
                {lesson.start_time}–{lesson.end_time}
              </bdi>{" "}
              <span>{lesson.subject}</span>
              {lesson.is_cancelled && <strong> (בוטל)</strong>}
            </li>
          ))}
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
    <section>
      <h2>יומן החדר</h2>
      {error && <p className="error">{errorText(error)}</p>}
      {decisions?.length === 0 && <p>עוד לא נרשמו פעולות בחדר הזה</p>}
      {decisions?.length > 0 && (
        <table className="journal">
          <thead>
            <tr>
              <th>זמן</th>
              <th>מזגן</th>
              <th>פעולה</th>
              <th>סיבה</th>
              <th>מקור</th>
            </tr>
          </thead>
          <tbody>
            {decisions.map((d) => (
              <tr key={d.id}>
                <td>
                  <bdi>{timeText(d.timestamp)}</bdi>
                </td>
                <td>
                  <bdi>{tags[d.ac_id] ?? d.ac_id}</bdi>
                </td>
                <td>{d.action_text}</td>
                <td>{d.reason}</td>
                <td>{d.source_text}</td>
              </tr>
            ))}
          </tbody>
        </table>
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

  return (
    <div>
      <Link to={`/?floor=${room.floor}`}>חזרה למפת הקומות</Link>
      <h1>
        {roomTitle(room)} – קומה {room.floor}
      </h1>
      {!connected && (
        <p className="no-live" role="status">
          אין חיבור חי
        </p>
      )}
      <p>
        נוכחות: {presenceText(room.presence)} | טמפרטורה: {temperatureText(room.temperature)}{" "}
        {room.sensors_stale && <Mark type="stale" />}
      </p>

      <h2>מזגנים</h2>
      {room.acs.length === 0 && <p>אין מזגנים</p>}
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

      <Lessons roomId={room.id} version={lessonsVersion} />
      <Journal room={room} version={journalVersion} />
    </div>
  );
}

export default function RoomPage() {
  const { id } = useParams();
  return <Room key={id} id={id} />; // חדר אחר = מסך חדש, בלי נתונים של החדר הקודם
}
