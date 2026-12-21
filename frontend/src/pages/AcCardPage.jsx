// מסך כרטיס מזגן (אישיו #35, FR-22).
//   /ac        חיפוש לפי תג, רשימת המזגנים, והוספת מזגן חדש (אב הבית)
//   /ac/:id    הכרטיס של מזגן אחד, לפי התג שעל המדבקה (AC-101-1)
// כולן צופות (השרת מסנן למזכירה את השנתון שלה). רק אב הבית עורך ומוסיף: השרת אומר את זה ב-can_edit.

import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { apiGet, apiPost, apiPut } from "../api.js";
import { errorText } from "../errorText.js";
import { useAuth } from "../useAuth.jsx";
import { Icon } from "../components/Icons.jsx";
import { Mark } from "../components/RoomCard.jsx";
import { formatTime } from "./FaultsPage.jsx";
import "./FaultsPage.css"; // הצבעים של סטטוס התקלה
import "./AcCardPage.css";

const CONTROL_LABELS = { ir: "שלט", ir_relay: "שלט וממסר" };
const STATUS_TEXT = { ok: "תקין" };
const SOURCE_LABELS = { auto: "זיהוי אוטומטי", caretaker: "אב הבית" };

function useLoad(path, version) {
  const [state, setState] = useState({ data: null, error: null });
  useEffect(() => {
    let cancelled = false;
    setState((prev) => ({ ...prev, error: null }));
    apiGet(path)
      .then((data) => !cancelled && setState({ data, error: null }))
      .catch((error) => !cancelled && setState({ data: null, error }));
    return () => {
      cancelled = true;
    };
  }, [path, version]);
  return state;
}

function shekels(amount) {
  return amount == null ? "–" : `${Number(amount).toLocaleString("he-IL")} ₪`;
}

function dateText(value) {
  return value ? new Date(value).toLocaleDateString("he-IL") : "–";
}

function hoursText(hours) {
  return hours == null ? "–" : Math.round(hours).toLocaleString("he-IL");
}

// ---------- חיפוש לפי תג ----------

function TagSearch({ acs }) {
  const navigate = useNavigate();
  const [text, setText] = useState("");
  const [message, setMessage] = useState("");

  function go(event) {
    event.preventDefault();
    const tag = text.trim().toUpperCase();
    if (!tag) return;
    // אפשר לכתוב תג מלא (AC-101-1) או רק חדר (101): אז נפתח המזגן הראשון שלו
    const exact = acs?.find((ac) => ac.tag === tag);
    const byRoom = acs?.find((ac) => ac.room_id === tag);
    const found = exact ?? byRoom;
    if (found || !acs) navigate(`/ac/${encodeURIComponent(found ? found.tag : tag)}`);
    else setMessage(`לא נמצא מזגן ${tag}`);
  }

  return (
    <form className="ac-search" onSubmit={go}>
      <label>
        <span className="visually-hidden">חיפוש לפי תג</span>
        <input
          list="ac-tags"
          value={text}
          placeholder="AC-101-1 / 101"
          dir="ltr"
          onChange={(e) => {
            setText(e.target.value);
            setMessage("");
          }}
        />
      </label>
      <datalist id="ac-tags">
        {acs?.map((ac) => (
          <option key={ac.tag} value={ac.tag} />
        ))}
      </datalist>
      <button type="submit" className="sm">פתיחה</button>
      {message && (
        <span className="error" role="alert">
          {message}
        </span>
      )}
    </form>
  );
}

// ---------- טופס פרטים: משמש גם לעריכה וגם להוספה ----------

function toForm(card) {
  return {
    manufacturer: card?.manufacturer ?? "",
    model: card?.model ?? "",
    year: card?.year ?? "",
    power_kw: card?.power_kw ?? "",
    position_in_room: card?.position_in_room ?? "",
    is_new: card?.is_new ?? false,
    control_method: card?.control_method ?? "ir",
    is_main: card?.is_main ?? false,
  };
}

// מה שולחים לשרת: מספרים כמספרים, ושדה ריק כ-null
function toBody(form) {
  const number = (v) => (v === "" || v === null ? null : Number(v));
  return { ...form, year: number(form.year), power_kw: number(form.power_kw) };
}

function DetailsForm({ form, setForm, mainLocked }) {
  const field = (name) => ({
    value: form[name],
    onChange: (e) => setForm({ ...form, [name]: e.target.value }),
  });
  return (
    <div className="ac-form-grid">
      <label>
        יצרן
        <input {...field("manufacturer")} maxLength={100} />
      </label>
      <label>
        דגם
        <input {...field("model")} maxLength={100} />
      </label>
      <label>
        שנת ייצור
        <input {...field("year")} type="number" min="1980" step="1" dir="ltr" />
      </label>
      <label>
        הספק (קילוואט)
        <input {...field("power_kw")} type="number" min="0" step="0.1" dir="ltr" />
      </label>
      <label>
        מיקום בחדר
        <input {...field("position_in_room")} maxLength={100} placeholder="למשל: קיר החלונות" />
      </label>
      <label>
        שיטת שליטה
        <select {...field("control_method")}>
          <option value="ir">שלט</option>
          <option value="ir_relay">שלט וממסר</option>
        </select>
      </label>
      <label className="ac-check">
        <input type="checkbox" checked={form.is_new} onChange={(e) => setForm({ ...form, is_new: e.target.checked })} />
        מזגן חדש
      </label>
      <label className="ac-check">
        <input
          type="checkbox"
          checked={form.is_main}
          disabled={mainLocked}
          onChange={(e) => setForm({ ...form, is_main: e.target.checked })}
        />
        מזגן ראשי בחדר
        {mainLocked && <small> (כדי לשנות, בוחרים מזגן אחר בחדר כראשי)</small>}
      </label>
    </div>
  );
}

function EditCard({ card, onSaved, onCancel }) {
  const [form, setForm] = useState(() => toForm(card));
  const [state, setState] = useState({ saving: false, error: "" });

  async function save(event) {
    event.preventDefault();
    setState({ saving: true, error: "" });
    try {
      const updated = await apiPut(`/api/acs/${encodeURIComponent(card.tag)}`, toBody(form));
      onSaved(updated);
    } catch (error) {
      setState({ saving: false, error: errorText(error) });
    }
  }

  return (
    <form className="ac-edit" onSubmit={save}>
      <h2>עריכת הכרטיס</h2>
      <DetailsForm form={form} setForm={setForm} mainLocked={card.is_main} />
      <div className="ac-form-buttons">
        <button type="submit" disabled={state.saving}>
          {state.saving ? "שומרת..." : "שמירה"}
        </button>
        <button type="button" onClick={onCancel} disabled={state.saving}>
          ביטול
        </button>
      </div>
      {state.error && (
        <p className="error" role="alert">
          {state.error}
        </p>
      )}
    </form>
  );
}

function AddAc({ onClose }) {
  const navigate = useNavigate();
  const { data: rooms } = useLoad("/api/rooms");
  const [roomId, setRoomId] = useState("");
  const [tag, setTag] = useState("");
  const [form, setForm] = useState(() => toForm(null));
  const [state, setState] = useState({ saving: false, error: "" });

  async function add(event) {
    event.preventDefault();
    setState({ saving: true, error: "" });
    try {
      const body = { ...toBody(form), room_id: roomId };
      if (tag.trim()) body.tag = tag.trim();
      const card = await apiPost("/api/acs", body);
      navigate(`/ac/${encodeURIComponent(card.tag)}`);
    } catch (error) {
      setState({ saving: false, error: errorText(error) });
    }
  }

  return (
    <form className="ac-edit ac-add-card" onSubmit={add}>
      <h2>מזגן חדש</h2>
      <div className="ac-form-grid">
        <label>
          חדר
          <select value={roomId} onChange={(e) => setRoomId(e.target.value)} required>
            <option value="">בחירת חדר</option>
            {rooms?.map((room) => (
              <option key={room.id} value={room.id}>
                {room.id} (קומה {room.floor})
              </option>
            ))}
          </select>
        </label>
        <label>
          תג (לא חובה)
          <input
            value={tag}
            onChange={(e) => setTag(e.target.value)}
            placeholder={roomId ? `נבחר לבד, למשל AC-${roomId}-3` : "נבחר לבד"}
            dir="ltr"
          />
        </label>
      </div>
      <DetailsForm form={form} setForm={setForm} mainLocked={false} />
      <div className="ac-form-buttons">
        <button type="submit" disabled={state.saving || !roomId}>
          {state.saving ? "מוסיפה..." : "הוספה"}
        </button>
        <button type="button" onClick={onClose} disabled={state.saving}>
          ביטול
        </button>
      </div>
      {state.error && (
        <p className="error" role="alert">
          {state.error}
        </p>
      )}
    </form>
  );
}

// ---------- הכרטיס ----------

function Details({ card }) {
  const rows = [
    ["חדר", <Link key="room" to={`/rooms/${card.room_id}`}>חדר {card.room_id} (קומה {card.floor})</Link>],
    ["ראשי או משני", card.is_main ? "ראשי" : "משני"],
    ["יצרן", card.manufacturer ?? "–"],
    ["דגם", card.model ?? "–"],
    ["שנת ייצור", card.year ?? "–"],
    ["חדש או ישן", card.is_new ? "חדש" : "ישן"],
    ["הספק", card.power_kw == null ? "–" : `${card.power_kw} קילוואט`],
    ["מיקום בחדר", card.position_in_room ?? "–"],
    ["שיטת שליטה", CONTROL_LABELS[card.control_method] ?? card.control_method],
    ["מדידת זרם", card.has_current_sensor ? "יש" : "אין"],
    ["נוסף למערכת", dateText(card.added_at)],
  ];
  return (
    <table className="ac-details">
      <tbody>
        {rows.map(([label, value]) => (
          <tr key={label}>
            <th>{label}</th>
            <td>{value}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Summary({ card }) {
  return (
    <div className="ac-summary">
      <div>
        <span className="ac-summary-label">מצב</span>
        {card.status === "ok" ? STATUS_TEXT.ok : <Mark type={card.status} />}
      </div>
      <div>
        <span className="ac-summary-label">שעות עבודה</span>
        {hoursText(card.work_hours)}
      </div>
      <div>
        <span className="ac-summary-label">מאז הניקוי האחרון</span>
        {hoursText(card.hours_since_cleaning)} שעות
      </div>
      <div>
        <span className="ac-summary-label">ניקוי אחרון</span>
        {dateText(card.last_cleaning)}
      </div>
    </div>
  );
}

function Faults({ faults }) {
  return (
    <section>
      <h2>תקלות</h2>
      {faults.length === 0 && <p>לא היו תקלות</p>}
      {faults.map((fault) => (
        <details key={fault.id} className="ac-fault">
          <summary>
            <bdi>{formatTime(fault.opened_at)}</bdi> – {fault.description}{" "}
            <span className={`fault-status fault-${fault.status}`}>{fault.status_label}</span>
          </summary>
          <p>מקור: {SOURCE_LABELS[fault.source] ?? fault.source}</p>
          {fault.history.length > 0 && (
            <ul>
              {fault.history.map((h, i) => (
                <li key={i}>
                  <bdi>{formatTime(h.timestamp)}</bdi>: {h.to_label}
                  {h.user_name && ` (${h.user_name})`}
                  {h.note && ` – ${h.note}`}
                </li>
              ))}
            </ul>
          )}
        </details>
      ))}
    </section>
  );
}

function Repairs({ repairs }) {
  const total = repairs.reduce((sum, r) => sum + (r.cost ?? 0), 0);
  return (
    <section>
      <h2>תיקונים</h2>
      {repairs.length === 0 ? (
        <p>לא היו תיקונים</p>
      ) : (
        <table className="journal">
          <thead>
            <tr>
              <th>תאריך</th>
              <th>מה נעשה</th>
              <th>טכנאי</th>
              <th>עלות</th>
            </tr>
          </thead>
          <tbody>
            {repairs.map((r) => (
              <tr key={r.id}>
                <td>{dateText(r.date)}</td>
                <td>{r.work_done}</td>
                <td>{r.technician ?? "–"}</td>
                <td>{shekels(r.cost)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th colSpan={3}>סך הכול</th>
              <th>{shekels(total)}</th>
            </tr>
          </tfoot>
        </table>
      )}
    </section>
  );
}

function Cleanings({ cleanings }) {
  return (
    <section>
      <h2>ניקויים</h2>
      {cleanings.length === 0 ? (
        <p>עוד לא נרשם ניקוי</p>
      ) : (
        <ul>
          {cleanings.map((c) => (
            <li key={c.id}>
              {dateText(c.date)}, אחרי {hoursText(c.work_hours_at_cleaning)} שעות עבודה
              {c.recorded_by && ` (${c.recorded_by})`}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Card({ tag, acs }) {
  const [version, setVersion] = useState(0);
  const { data: loaded, error } = useLoad(`/api/acs/${encodeURIComponent(tag)}`, version);
  const [saved, setSaved] = useState(null); // הכרטיס שהשרת החזיר אחרי שמירה
  const [editing, setEditing] = useState(false);
  const card = saved ?? loaded;

  if (error) return <h1>{errorText(error)}</h1>;
  if (!card) return <p>טוענת...</p>;

  return (
    <div>
      <h1>
        כרטיס מזגן <bdi>{card.tag}</bdi>
      </h1>
      <Summary card={card} />
      {card.replacement_reasons.length > 0 && (
        <div className="ac-replace">
          <strong>מומלץ לשקול החלפה</strong>
          <ul>
            {card.replacement_reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </div>
      )}
      {editing ? (
        <EditCard
          card={card}
          onCancel={() => setEditing(false)}
          onSaved={(updated) => {
            setSaved(updated);
            setEditing(false);
          }}
        />
      ) : (
        <>
          <Details card={card} />
          {card.can_edit && (
            <button type="button" className="ac-edit-open" onClick={() => setEditing(true)}>
              עריכת הכרטיס
            </button>
          )}
        </>
      )}
      <Faults faults={card.faults} />
      <Repairs repairs={card.repairs} />
      <Cleanings cleanings={card.cleanings} />
      <button
        type="button"
        className="ac-refresh"
        onClick={() => {
          setSaved(null);
          setVersion((v) => v + 1);
        }}
      >
        רענון
      </button>
      {acs && <OtherAcsInRoom card={card} acs={acs} />}
    </div>
  );
}

function OtherAcsInRoom({ card, acs }) {
  const others = acs.filter((ac) => ac.room_id === card.room_id && ac.tag !== card.tag);
  if (others.length === 0) return null;
  return (
    <p>
      עוד בחדר {card.room_id}:{" "}
      {others.map((ac, i) => (
        <span key={ac.tag}>
          {i > 0 && ", "}
          <Link to={`/ac/${encodeURIComponent(ac.tag)}`}>
            <bdi>{ac.tag}</bdi>
          </Link>
        </span>
      ))}
    </p>
  );
}

const AC_STATUS = {
  ok: { label: "תקין", tone: "ok" },
  suspect: { label: "חשד לתקלה", tone: "suspect" },
  faulty: { label: "תקול", tone: "faulty" },
};

// המזגנים מקובצים לפי חדר, והחדרים לפי קומה
function byRoom(acs) {
  const rooms = new Map();
  for (const ac of acs) {
    if (!rooms.has(ac.room_id)) rooms.set(ac.room_id, { id: ac.room_id, floor: ac.floor, acs: [] });
    rooms.get(ac.room_id).acs.push(ac);
  }
  return [...rooms.values()];
}

function RoomAcs({ room, open, onToggle }) {
  const faulty = room.acs.filter((ac) => ac.status === "faulty").length;
  const suspect = room.acs.filter((ac) => ac.status === "suspect").length;
  const tone = faulty ? "faulty" : suspect ? "suspect" : "ok";
  const count = room.acs.length === 1 ? "מזגן אחד" : `${room.acs.length} מזגנים`;

  return (
    <div className={`ac-room ac-room-${tone} ${open ? "is-open" : ""}`}>
      <button type="button" className="ac-room-head" aria-expanded={open} onClick={onToggle}>
        <span>
          <span className="ac-room-name">חדר {room.id}</span>
          <span className="ac-room-count">
            {count}
            {faulty > 0 && <span className="ac-room-flag ac-flag-faulty"> · תקלה</span>}
            {!faulty && suspect > 0 && <span className="ac-room-flag ac-flag-suspect"> · חשד</span>}
          </span>
        </span>
        <span className="ac-room-dots" aria-hidden="true">
          {room.acs.map((ac) => (
            <i key={ac.tag} className={`ac-dot ac-dot-${ac.status}`} />
          ))}
        </span>
      </button>
      {open && (
        <ul className="ac-room-list">
          {room.acs.map((ac) => {
            const status = AC_STATUS[ac.status] ?? AC_STATUS.ok;
            return (
              <li key={ac.tag}>
                <Link to={`/ac/${encodeURIComponent(ac.tag)}`}>
                  <span className="ac-row-tag">
                    <bdi dir="ltr">{ac.tag}</bdi>
                    {ac.is_main && <span className="ac-row-role">ראשי</span>}
                  </span>
                  <span className={`ac-row-status ac-status-${status.tone}`}>
                    <i className={`ac-dot ac-dot-${ac.status}`} />
                    {status.label}
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function AcList({ acs }) {
  const rooms = byRoom(acs);
  const floors = [...new Set(rooms.map((room) => room.floor))].sort((a, b) => a - b);
  const [floor, setFloor] = useState(floors[0]);
  const [openRooms, setOpenRooms] = useState(() => new Set());
  const shown = rooms.filter((room) => room.floor === (floors.includes(floor) ? floor : floors[0]));

  function toggle(id) {
    setOpenRooms((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <>
      <div className="chips ac-floors" role="group" aria-label="קומה">
        {floors.map((f) => (
          <button
            key={f}
            type="button"
            className={f === floor ? "on" : undefined}
            aria-pressed={f === floor}
            onClick={() => setFloor(f)}
          >
            קומה {f}
          </button>
        ))}
      </div>
      <div className="ac-rooms">
        {shown.map((room) => (
          <RoomAcs key={room.id} room={room} open={openRooms.has(room.id)} onToggle={() => toggle(room.id)} />
        ))}
      </div>
    </>
  );
}

function listSummary(acs) {
  if (!acs) return "";
  const parts = [`${acs.length} מזגנים`];
  const faulty = acs.filter((ac) => ac.status === "faulty").length;
  const suspect = acs.filter((ac) => ac.status === "suspect").length;
  if (faulty) parts.push(`${faulty} תקולים`);
  if (suspect) parts.push(suspect === 1 ? "אחד בחשד" : `${suspect} בחשד`);
  return parts.join(" · ");
}

export default function AcCardPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { data: acs, error } = useLoad("/api/acs", id);
  const [adding, setAdding] = useState(false);
  const canAdd = user?.role === "caretaker";

  if (id) {
    return (
      <div className="ac-page">
        <Link to="/ac">כל המזגנים</Link>
        <TagSearch acs={acs} />
        <Card key={id} tag={id} acs={acs} />
      </div>
    );
  }

  return (
    <div className="ac-page">
      <div className="page-head">
        <div>
          <h1>כרטיסי מזגנים</h1>
          <p>{listSummary(acs)}</p>
        </div>
        <div className="ac-head-tools">
          <TagSearch acs={acs} />
          {canAdd && !adding && (
            <button type="button" className="primary" onClick={() => setAdding(true)}>
              <Icon name="plus" size={16} />
              מזגן חדש
            </button>
          )}
        </div>
      </div>
      {adding && <AddAc onClose={() => setAdding(false)} />}
      {error && <p className="error">{errorText(error)}</p>}
      {acs?.length === 0 && <p>אין מזגנים</p>}
      {acs?.length > 0 && <AcList acs={acs} />}
    </div>
  );
}
