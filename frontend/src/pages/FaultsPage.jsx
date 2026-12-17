// רשימת התקלות (אישיו #27). כולן צופות (השרת מסנן למזכירה את השנתון שלה), רק אב הבית משנה.
// השרת קובע אילו כפתורים מותרים לכל תקלה (actions, can_repair) ומה לא טופל בזמן (overdue).

import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, apiPost } from "../api.js";
import AddFaultForm from "../components/AddFaultForm.jsx";
import { errorText } from "../errorText.js";
import { useAuth } from "../useAuth.jsx";
import "./FaultsPage.css";

const REFRESH_MS = 30000;

// הסינון לפי סטטוס, ומה שולחים לשרת בכל בחירה
const STATUS_FILTERS = [
  { label: "כל הפעילות", query: {} },
  { label: "חשד", query: { status: "suspect" } },
  { label: "פתוחה", query: { status: "open" } },
  { label: "בטיפול", query: { status: "in_progress" } },
  { label: "תוקן ובבדיקה", query: { status: "fixed_testing" } },
  { label: "נסגרה", query: { status: "closed" } },
  { label: "הכול, כולל סגורות", query: { include_closed: "true" } },
];

const ACTION_LABELS = {
  confirm: "מאשר תקלה",
  false_alarm: "התראת שווא",
  start_work: "בטיפול",
};

const SOURCE_LABELS = { auto: "זיהוי אוטומטי", caretaker: "אב הבית" };
const CLOSE_LABELS = { fixed: "תוקן", false_alarm: "התראת שווא" };
const SENSOR_LABELS = { presence: "נוכחות", room_temp: "טמפרטורת החדר" };

function formatTime(timestamp) {
  return new Date(timestamp).toLocaleString("he-IL", { dateStyle: "short", timeStyle: "short" });
}

function today() {
  return new Date().toLocaleDateString("sv-SE"); // YYYY-MM-DD לפי השעון המקומי
}

// התקלות מהשרת. נטענות שוב כל חצי דקה, ואחרי כל פעולה (reload).
function useFaults(path) {
  const [faults, setFaults] = useState(null);
  const [error, setError] = useState("");
  const lastRequest = useRef(0);

  const reload = useCallback(async () => {
    const request = ++lastRequest.current;
    const isCurrent = () => request === lastRequest.current; // תשובה שהתעכבה לא דורסת חדשה
    try {
      const data = await apiGet(path);
      if (!isCurrent()) return;
      setFaults(data);
      setError("");
    } catch (e) {
      if (isCurrent()) setError(errorText(e));
    }
  }, [path]);

  useEffect(() => {
    reload();
    const timer = setInterval(reload, REFRESH_MS);
    return () => {
      clearInterval(timer);
      lastRequest.current++;
    };
  }, [reload]);

  return { faults, error, reload };
}

function Place({ fault }) {
  return (
    <>
      <Link to={`/rooms/${fault.room_id}`}>חדר {fault.room_id}</Link>
      <div>
        {fault.kind === "ac" ? "מזגן " : "חיישן "}
        <bdi>{fault.kind === "ac" ? fault.ac_tag : (SENSOR_LABELS[fault.sensor] ?? fault.sensor)}</bdi>
      </div>
    </>
  );
}

function Status({ fault }) {
  return (
    <>
      <span className={`fault-status fault-${fault.status}`}>{fault.status_label}</span>
      {fault.close_reason && <div>{CLOSE_LABELS[fault.close_reason]}</div>}
      {fault.reopened && fault.status !== "closed" && <div>נפתחה מחדש: התיקון לא הצליח</div>}
      {fault.overdue && <div className="fault-overdue-text">⚠ לא טופלה בזמן</div>}
    </>
  );
}

function RepairForm({ busy, onSave, onCancel }) {
  function submit(event) {
    event.preventDefault();
    const form = new FormData(event.target);
    const cost = form.get("cost");
    onSave({
      work_done: form.get("work_done"),
      cost: cost === "" ? null : Number(cost),
      technician: form.get("technician"),
      date: form.get("date"),
    });
  }
  return (
    <form className="repair-form" onSubmit={submit}>
      <label className="repair-work">
        מה תוקן
        <input name="work_done" required maxLength={500} autoFocus />
      </label>
      <label>
        עלות (₪)
        <input name="cost" type="number" min="0" step="any" />
      </label>
      <label>
        שם הטכנאי
        <input name="technician" maxLength={100} />
      </label>
      <label>
        תאריך
        <input name="date" type="date" required defaultValue={today()} max={today()} />
      </label>
      <button type="submit" disabled={busy}>
        שמירת התיקון
      </button>
      <button type="button" onClick={onCancel} disabled={busy}>
        ביטול
      </button>
    </form>
  );
}

function FaultRow({ fault, canEdit, reload }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [repairing, setRepairing] = useState(false);

  async function send(path, body) {
    setBusy(true);
    setError("");
    try {
      await apiPost(`/api/faults/${fault.id}/${path}`, body);
      setRepairing(false);
      await reload();
    } catch (e) {
      setError(errorText(e));
      if (e.status === 409) await reload(); // הסטטוס השתנה בינתיים
    } finally {
      setBusy(false);
    }
  }

  function act(action) {
    if (action === "false_alarm" && !window.confirm("לסגור את התקלה כהתראת שווא? אי אפשר לפתוח אותה מחדש.")) {
      return;
    }
    send("actions", { action });
  }

  return (
    <Fragment>
      <tr className={fault.overdue ? "fault-overdue" : undefined}>
        <td>
          <Status fault={fault} />
        </td>
        <td>
          <Place fault={fault} />
        </td>
        <td className="fault-description">{fault.description}</td>
        <td>{SOURCE_LABELS[fault.source]}</td>
        <td>{formatTime(fault.opened_at)}</td>
        <td>{formatTime(fault.updated_at)}</td>
        {canEdit && (
          <td className="fault-actions">
            {fault.actions.map((action) => (
              <button key={action} type="button" disabled={busy} onClick={() => act(action)}>
                {ACTION_LABELS[action]}
              </button>
            ))}
            {fault.can_repair && !repairing && (
              <button type="button" disabled={busy} onClick={() => setRepairing(true)}>
                רישום תיקון
              </button>
            )}
            {error && (
              <div className="error" role="alert">
                {error}
              </div>
            )}
          </td>
        )}
      </tr>
      {repairing && fault.can_repair && (
        <tr>
          <td colSpan={7}>
            <RepairForm
              busy={busy}
              onSave={(repair) => send("repairs", repair)}
              onCancel={() => setRepairing(false)}
            />
          </td>
        </tr>
      )}
    </Fragment>
  );
}

export default function FaultsPage() {
  const { user } = useAuth();
  const canEdit = user.role === "caretaker";
  const [statusIndex, setStatusIndex] = useState(0);
  const [kind, setKind] = useState("");
  const [text, setText] = useState("");

  const query = new URLSearchParams({ ...STATUS_FILTERS[statusIndex].query, limit: "1000" });
  if (kind) query.set("kind", kind);
  const { faults, error, reload } = useFaults(`/api/faults?${query}`);

  const search = text.trim().toLowerCase();
  const shown = faults?.filter((f) =>
    [f.room_id, f.ac_id, f.ac_tag, f.description].some((v) => v?.toLowerCase().includes(search)),
  );

  return (
    <div>
      <h1>תקלות</h1>
      {!canEdit && <p>צפייה בלבד. רק אב הבית יכול לשנות.</p>}
      <div className="fault-filters">
        <label>
          סטטוס{" "}
          <select value={statusIndex} onChange={(e) => setStatusIndex(Number(e.target.value))}>
            {STATUS_FILTERS.map(({ label }, i) => (
              <option key={label} value={i}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          סוג{" "}
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">הכול</option>
            <option value="ac">מזגן</option>
            <option value="sensor">חיישן</option>
          </select>
        </label>
        <label>
          חיפוש{" "}
          <input type="search" value={text} onChange={(e) => setText(e.target.value)}
            placeholder="חדר, מזגן או תיאור" />
        </label>
      </div>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!faults && !error && <p>טוענת...</p>}
      {shown?.length === 0 && <p>אין תקלות להצגה</p>}
      {shown?.length > 0 && (
        <table className="faults-table">
          <thead>
            <tr>
              <th>סטטוס</th>
              <th>מיקום</th>
              <th>תיאור</th>
              <th>מקור</th>
              <th>נפתחה</th>
              <th>עודכנה</th>
              {canEdit && <th>פעולות</th>}
            </tr>
          </thead>
          <tbody>
            {shown.map((fault) => (
              <FaultRow key={fault.id} fault={fault} canEdit={canEdit} reload={reload} />
            ))}
          </tbody>
        </table>
      )}
      <AddFaultForm onAdded={reload} />
    </div>
  );
}
