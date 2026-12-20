// רשימת התקלות (אישיו #27, עיצוב #108). כולן צופות (השרת מסנן למזכירה את השנתון שלה), רק אב הבית משנה.
// השרת קובע אילו כפתורים מותרים לכל תקלה (actions, can_repair) ומה לא טופל בזמן (overdue).
// כל תקלה מוצגת ככרטיס: מה, איפה, סטטוס, ובשורה התחתונה הפעולות.

import { useState } from "react";
import { Link } from "react-router-dom";
import { apiPost } from "../api.js";
import AddFaultForm from "../components/AddFaultForm.jsx";
import { Icon } from "../components/Icons.jsx";
import { errorText } from "../errorText.js";
import { useAuth } from "../useAuth.jsx";
import { usePolling } from "../usePolling.js";
import "./FaultsPage.css";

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

const KIND_FILTERS = [
  { label: "הכול", value: "" },
  { label: "מזגנים", value: "ac" },
  { label: "חיישנים", value: "sensor" },
];

const ACTION_LABELS = {
  confirm: "מאשר תקלה",
  false_alarm: "התראת שווא",
  start_work: "בטיפול",
};

const SOURCE_LABELS = { auto: "זוהתה אוטומטית", caretaker: "אב הבית הוסיף" };
const CLOSE_LABELS = { fixed: "תוקן", false_alarm: "התראת שווא" };
const SENSOR_LABELS = { presence: "נוכחות", room_temp: "טמפרטורת החדר" };

export function formatTime(timestamp) {
  return new Date(timestamp).toLocaleString("he-IL", { dateStyle: "short", timeStyle: "short" });
}

function formatDay(timestamp) {
  return new Date(timestamp).toLocaleDateString("he-IL", { day: "numeric", month: "numeric" });
}

function today() {
  return new Date().toLocaleDateString("sv-SE"); // YYYY-MM-DD לפי השעון המקומי
}

// משמש גם במסך "מה קורה עכשיו"
export function Place({ fault }) {
  return (
    <>
      <Link to={`/rooms/${fault.room_id}`}>חדר {fault.room_id}</Link>
      <div>
        {fault.kind === "ac" ? "מזגן " : "חיישן "}
        {fault.kind === "ac" ? (
          <Link to={`/ac/${encodeURIComponent(fault.ac_tag)}`}>
            <bdi>{fault.ac_tag}</bdi>
          </Link>
        ) : (
          <bdi>{SENSOR_LABELS[fault.sensor] ?? fault.sensor}</bdi>
        )}
      </div>
    </>
  );
}

// משמש גם במסך "מה קורה עכשיו"
export function Status({ fault }) {
  return (
    <span className="fault-pills">
      <span className={`fault-status fault-${fault.status}`}>{fault.status_label}</span>
      {fault.close_reason && <span className="fault-status fault-closed">{CLOSE_LABELS[fault.close_reason]}</span>}
      {fault.reopened && fault.status !== "closed" && <span className="fault-status fault-reopened">נפתחה מחדש</span>}
      {fault.overdue && <span className="fault-status fault-late">לא טופלה בזמן</span>}
    </span>
  );
}

function Title({ fault }) {
  if (fault.kind === "ac") {
    return (
      <>
        מזגן{" "}
        <Link to={`/ac/${encodeURIComponent(fault.ac_tag)}`}>
          <bdi dir="ltr">{fault.ac_tag}</bdi>
        </Link>
        {" · "}
        <Link to={`/rooms/${fault.room_id}`}>חדר {fault.room_id}</Link>
      </>
    );
  }
  return (
    <>
      חיישן {SENSOR_LABELS[fault.sensor] ?? fault.sensor}
      {" · "}
      <Link to={`/rooms/${fault.room_id}`}>חדר {fault.room_id}</Link>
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
    <form className="fault-panel repair-form" onSubmit={submit}>
      <div className="fault-panel-title">רישום תיקון</div>
      <div className="repair-fields">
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
      </div>
      <div className="fault-panel-buttons">
        <button type="submit" disabled={busy}>
          שמירת התיקון
        </button>
        <button type="button" className="ghost" onClick={onCancel} disabled={busy}>
          ביטול
        </button>
      </div>
    </form>
  );
}

// ההודעה לטכנאי (#102): אב הבית עורך את הטקסט ומעתיק אותו
function TechnicianMessage({ text, onChange, onClose }) {
  const [copyState, setCopyState] = useState("");

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopyState("הועתק ✓");
    } catch {
      setCopyState("ההעתקה נכשלה. אפשר לסמן את הטקסט ולהעתיק ידנית.");
    }
  }

  return (
    <div className="fault-panel technician-message">
      <div className="fault-panel-head">
        <span className="fault-icon fault-icon-teal">
          <Icon name="message" size={18} />
        </span>
        <div>
          <div className="fault-panel-title">הודעה לטכנאי</div>
          <div className="fault-sub">נבנתה מנתוני המערכת · אפשר לערוך</div>
        </div>
      </div>
      <textarea
        aria-label="הודעה לטכנאי"
        value={text}
        onChange={(e) => {
          onChange(e.target.value);
          setCopyState(""); // מה שהועתק כבר לא זהה לטקסט
        }}
        rows={14}
      />
      <div className="fault-panel-buttons">
        <button type="button" className="primary" onClick={copy}>
          העתקה
        </button>
        <button type="button" className="ghost" onClick={onClose}>
          סגירה
        </button>
        {copyState && <span role="status">{copyState}</span>}
      </div>
    </div>
  );
}

function FaultCard({ fault, canEdit, reload }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [repairing, setRepairing] = useState(false);
  const [message, setMessage] = useState(null); // null = ההודעה לא פתוחה

  async function prepareMessage() {
    setBusy(true);
    setError("");
    try {
      setMessage((await apiPost(`/api/faults/${fault.id}/technician-message`)).message);
    } catch (e) {
      setError(errorText(e));
      if (e.status === 400 || e.status === 404) await reload(); // התקלה כבר לא פעילה
    } finally {
      setBusy(false);
    }
  }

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

  const closed = fault.status === "closed";
  const tone = closed ? "grey" : fault.status === "suspect" ? "amber" : "red";
  const hasActions = canEdit && (fault.actions.length > 0 || fault.can_repair || fault.can_prepare_message);
  const updated = fault.updated_at !== fault.opened_at ? ` · עודכנה ${formatDay(fault.updated_at)}` : "";

  return (
    <article className={`fault-card fault-card-${tone} ${fault.overdue ? "is-late" : ""}`}>
      <div className="fault-top">
        <div className="fault-main">
          <span className={`fault-icon fault-icon-${tone}`}>
            <Icon name={fault.kind === "ac" ? "/ac" : "sensor"} size={20} />
          </span>
          <div>
            <div className="fault-title">
              <Title fault={fault} />
            </div>
            <div className="fault-description">{fault.description}</div>
            <div className="fault-sub">
              {SOURCE_LABELS[fault.source]} · נפתחה {formatDay(fault.opened_at)}
              {updated}
            </div>
          </div>
        </div>
        <Status fault={fault} />
      </div>

      {hasActions && (
        <div className="fault-actions">
          <div className="fault-actions-main">
            {fault.actions.map((action) => (
              <button key={action} type="button" className="sm" disabled={busy} onClick={() => act(action)}>
                {ACTION_LABELS[action]}
              </button>
            ))}
            {fault.can_repair && !repairing && (
              <button type="button" className="sm" disabled={busy} onClick={() => setRepairing(true)}>
                רישום תיקון
              </button>
            )}
          </div>
          {fault.can_prepare_message && message === null && (
            <button type="button" className="primary sm" disabled={busy} onClick={prepareMessage}>
              <Icon name="message" size={16} />
              הכן הודעה לטכנאי
            </button>
          )}
        </div>
      )}
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}

      {message !== null && fault.can_prepare_message && (
        <TechnicianMessage text={message} onChange={setMessage} onClose={() => setMessage(null)} />
      )}
      {repairing && fault.can_repair && (
        <RepairForm busy={busy} onSave={(repair) => send("repairs", repair)} onCancel={() => setRepairing(false)} />
      )}
    </article>
  );
}

function summary(faults, statusIndex) {
  if (!faults) return "";
  const count = faults.length;
  const what = statusIndex === 0 ? (count === 1 ? "תקלה פעילה" : "תקלות פעילות") : count === 1 ? "תקלה" : "תקלות";
  const parts = [`${count} ${what}`];
  const reopened = faults.filter((f) => f.reopened && f.status !== "closed").length;
  if (reopened) parts.push(reopened === 1 ? "אחת נפתחה מחדש" : `${reopened} נפתחו מחדש`);
  const late = faults.filter((f) => f.overdue).length;
  if (late) parts.push(late === 1 ? "אחת לא טופלה בזמן" : `${late} לא טופלו בזמן`);
  return parts.join(" · ");
}

export default function FaultsPage() {
  const { user } = useAuth();
  const canEdit = user.role === "caretaker";
  const [statusIndex, setStatusIndex] = useState(0);
  const [kind, setKind] = useState("");
  const [text, setText] = useState("");
  const [adding, setAdding] = useState(false);

  const query = new URLSearchParams({ ...STATUS_FILTERS[statusIndex].query, limit: "1000" });
  if (kind) query.set("kind", kind);
  const { data: faults, error, reload } = usePolling(`/api/faults?${query}`);

  const search = text.trim().toLowerCase();
  const shown = faults?.filter((f) =>
    [f.room_id, f.ac_id, f.ac_tag, f.description].some((v) => v?.toLowerCase().includes(search)),
  );

  return (
    <div className="faults-page">
      <div className="page-head">
        <div>
          <h1>תקלות</h1>
          <p>{canEdit ? summary(faults, statusIndex) : "צפייה בלבד. רק אב הבית יכול לשנות."}</p>
        </div>
        {canEdit && !adding && (
          <button type="button" className="primary" onClick={() => setAdding(true)}>
            <Icon name="plus" size={16} />
            תקלה חדשה
          </button>
        )}
      </div>

      {adding && (
        <div className="fault-add-card">
          <button type="button" className="fault-add-close" aria-label="סגירה" onClick={() => setAdding(false)}>
            <Icon name="close" size={16} />
          </button>
          <AddFaultForm
            onAdded={() => {
              setAdding(false);
              reload();
            }}
          />
        </div>
      )}

      <div className="fault-filters">
        <div className="chips" role="group" aria-label="סטטוס">
          {STATUS_FILTERS.map(({ label }, i) => (
            <button
              key={label}
              type="button"
              className={i === statusIndex ? "on" : undefined}
              aria-pressed={i === statusIndex}
              onClick={() => setStatusIndex(i)}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="fault-filters-side">
          <div className="segmented" role="group" aria-label="סוג">
            {KIND_FILTERS.map(({ label, value }) => (
              <button
                key={label}
                type="button"
                className={value === kind ? "on" : undefined}
                aria-pressed={value === kind}
                onClick={() => setKind(value)}
              >
                {label}
              </button>
            ))}
          </div>
          <input
            type="search"
            className="fault-search"
            aria-label="חיפוש"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="חיפוש חדר, מזגן או תיאור"
          />
        </div>
      </div>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!faults && !error && <p className="faint">טוענת...</p>}
      {shown?.length === 0 && <div className="fault-empty">אין תקלות להצגה</div>}
      <div className="fault-list">
        {shown?.map((fault) => (
          <FaultCard key={fault.id} fault={fault} canEdit={canEdit} reload={reload} />
        ))}
      </div>
    </div>
  );
}
