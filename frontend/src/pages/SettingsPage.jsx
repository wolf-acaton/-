// מסך הכללים וההגדרות (אישיו #14), כולל חריגים לשעת הסגירה (אישיו #22). כולן צופות, רק אב הבית עורכת.
// בעיצוב של #108: כל קבוצה מוצגת כטקסט (מצב צפייה). אב הבית לוחץ "עריכה" בקבוצה, משנה, ולוחץ "שמירה" אחד.
// השרת בודק את ההרשאה ואת הערכים בעצמו, וההודעה שלו מוצגת ליד השורה שנכשלה.

import { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from "../api.js";
import { useAuth } from "../useAuth.jsx";
import { errorText, useSave } from "../useSave.js";
import { PARAM_LABELS, REFERENCE_LABELS } from "../settingsLabels.js";
import "./SettingsPage.css";

const PARTS = [
  { part: "A", title: "חיסכון בחשמל", subtitle: "כללי חלק א'" },
  { part: "B", title: "תחזוקה", subtitle: "כללי חלק ב'" },
];

// איזה שדה מתאים לערך: לפי הערך השמור (ריק = מספר שעוד לא מולא)
function kindOf(value) {
  if (typeof value === "boolean") return "flag";
  if (typeof value === "string") return "time";
  return "number";
}

function showValue(value) {
  if (typeof value === "boolean") return value ? "כן" : "לא";
  if (value === null || value === undefined || value === "") return "—";
  return REFERENCE_LABELS[value] ?? String(value);
}

function ValueInput({ kind, value, onChange, label }) {
  if (kind === "flag") {
    return (
      <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} aria-label={label} />
    );
  }
  if (kind === "time") {
    return <input type="time" value={value} onChange={(e) => onChange(e.target.value)} aria-label={label} />;
  }
  const toNumber = (text) => (text === "" ? null : Number(text));
  return (
    <input
      type="number"
      step="any"
      value={value ?? ""}
      onChange={(e) => onChange(toNumber(e.target.value))}
      aria-label={label}
    />
  );
}

function Switch({ on, onChange, label }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} className={`switch ${on ? "" : "off"}`}
            onClick={() => onChange(!on)} />
  );
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// ---------- קבוצה עם צפייה ועריכה ----------

// items: [{key, ...}] במצב השמור. send(item, draft) שולחת שינוי אחד לשרת ומחזירה את הפריט אחרי השמירה.
// view(item) מציג שורה בצפייה. edit(draft, setDraft) מציג אותה בעריכה.
function Group({ title, subtitle, canEdit, items, send, view, edit, extra }) {
  const [saved, setSaved] = useState(items);
  const [drafts, setDrafts] = useState(null); // null = מצב צפייה
  const [errors, setErrors] = useState({});
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");

  const editing = drafts !== null;
  const changed = editing ? saved.filter((item) => !same(item, drafts[item.key])) : [];

  function start() {
    setDrafts(Object.fromEntries(saved.map((item) => [item.key, item])));
    setErrors({});
    setMessage("");
  }

  function cancel() {
    setDrafts(null);
    setErrors({});
  }

  async function save() {
    setSaving(true);
    setMessage("");
    const newErrors = {};
    let list = saved;
    for (const item of changed) {
      try {
        const result = await send(item, drafts[item.key]);
        list = list.map((i) => (i.key === item.key ? result : i));
      } catch (error) {
        newErrors[item.key] = errorText(error);
      }
    }
    setSaved(list);
    setErrors(newErrors);
    setSaving(false);
    if (Object.keys(newErrors).length === 0) {
      setDrafts(null);
      setMessage(changed.length ? "נשמר" : "");
    } else {
      // מה שנשמר מתעדכן, ומה שנכשל נשאר בעריכה עם ההודעה של השרת
      setDrafts((d) => ({ ...d, ...Object.fromEntries(list.filter((i) => !newErrors[i.key]).map((i) => [i.key, i])) }));
    }
  }

  return (
    <section className={`settings-card ${editing ? "is-editing" : ""}`}>
      <div className="settings-card-head">
        <div>
          <h2>{title}</h2>
          {subtitle && <p className="settings-sub">{subtitle}</p>}
        </div>
        {canEdit && (
          <div className="settings-actions">
            {message && !editing && (
              <span className="saved" role="status">
                {message}
              </span>
            )}
            {editing ? (
              <>
                <button type="button" onClick={cancel} disabled={saving}>
                  ביטול
                </button>
                <button type="button" className="primary" onClick={save} disabled={saving || changed.length === 0}>
                  {saving ? "שומרת..." : "שמירה"}
                </button>
              </>
            ) : (
              <button type="button" onClick={start}>
                עריכה
              </button>
            )}
          </div>
        )}
      </div>
      <ul className="settings-list">
        {saved.map((item) => (
          <li key={item.key} className={editing && !same(item, drafts[item.key]) ? "is-changed" : ""}>
            {editing
              ? edit(drafts[item.key], (draft) => setDrafts((d) => ({ ...d, [item.key]: draft })))
              : view(item)}
            {errors[item.key] && (
              <p className="error" role="alert">
                {errors[item.key]}
              </p>
            )}
          </li>
        ))}
      </ul>
      {editing && saved.length > 4 && (
        // בקבוצה ארוכה: עוד כפתור שמירה בסוף, כדי לא לגלול חזרה למעלה
        <div className="settings-actions settings-actions-bottom">
          <button type="button" onClick={cancel} disabled={saving}>
            ביטול
          </button>
          <button type="button" className="primary" onClick={save} disabled={saving || changed.length === 0}>
            {saving ? "שומרת..." : `שמירה${changed.length ? ` (${changed.length})` : ""}`}
          </button>
        </div>
      )}
      {extra}
    </section>
  );
}

// ---------- הגדרות ----------

function settingItems(settings) {
  return settings.map((s) => ({ key: `s:${s.key}`, id: s.key, label: s.description, value: s.value }));
}

async function sendSetting(item, draft) {
  const saved = await apiPut(`/api/settings/${item.id}`, { value: draft.value });
  return { ...item, value: saved.value };
}

function SettingView(item) {
  return (
    <div className="setting-row">
      <span className={`dot ${item.value === false ? "off" : ""}`} aria-hidden="true" />
      <span className="setting-label">{item.label}</span>
      <strong className="setting-value">{showValue(item.value)}</strong>
    </div>
  );
}

function SettingEdit(draft, setDraft) {
  return (
    <label className="setting-row">
      <span className="dot" aria-hidden="true" />
      <span className="setting-label">{draft.label}</span>
      <ValueInput kind={kindOf(draft.value)} value={draft.value} label={draft.label}
                  onChange={(value) => setDraft({ ...draft, value })} />
    </label>
  );
}

// ---------- כללים ----------

function ruleItem(rule) {
  return { ...rule, key: rule.code };
}

function RuleTitle({ rule }) {
  return (
    <span className="rule-title">
      <strong>{rule.name}</strong>
      <span className={`rule-code ${rule.is_cancelled ? "off" : ""}`}>{rule.code}</span>
    </span>
  );
}

function RuleView(rule) {
  const active = rule.is_active && !rule.is_cancelled;
  return (
    <div className={`rule-row ${active ? "" : "is-off"}`}>
      <span className={`dot ${active ? "" : "off"}`} aria-hidden="true" />
      <div className="rule-body">
        <RuleTitle rule={rule} />
        <div className="rule-values">
          {rule.is_cancelled ? (
            !rule.note && <span>בוטל</span>
          ) : !rule.is_active ? (
            <span>כבוי</span>
          ) : (
            Object.entries(rule.params).map(([key, value]) => (
              <span key={key}>
                {PARAM_LABELS[key] ?? key}: <strong>{showValue(value)}</strong>
              </span>
            ))
          )}
        </div>
        {rule.note && <div className="note">{rule.note}</div>}
      </div>
    </div>
  );
}

function RuleEdit(draft, setDraft) {
  if (draft.is_cancelled) return RuleView(draft);
  const setParam = (key, value) => setDraft({ ...draft, params: { ...draft.params, [key]: value } });
  return (
    <div className="rule-row">
      <Switch on={draft.is_active} label={`${draft.name} פעיל`}
              onChange={(is_active) => setDraft({ ...draft, is_active })} />
      <div className="rule-body">
        <RuleTitle rule={draft} />
        <div className="rule-values">
          {Object.entries(draft.params).map(([key, value]) => {
            const label = PARAM_LABELS[key] ?? key;
            return draft.read_only.includes(key) ? (
              <span key={key}>
                {label}: <strong>{showValue(value)}</strong>
              </span>
            ) : (
              <label key={key}>
                {label}:{" "}
                <ValueInput kind={kindOf(value)} value={value} label={label} onChange={(v) => setParam(key, v)} />
              </label>
            );
          })}
        </div>
        {draft.note && <div className="note">{draft.note}</div>}
      </div>
    </div>
  );
}

async function sendRule(rule, draft) {
  const params = Object.fromEntries(Object.entries(draft.params).filter(([key]) => !rule.read_only.includes(key)));
  return ruleItem(await apiPatch(`/api/rules/${rule.code}`, { params, is_active: draft.is_active }));
}

// ---------- ימים מיוחדים ----------

// "2026-12-18" -> "18.12.2026"
function showDate(isoDate) {
  return isoDate.split("-").reverse().join(".");
}

function NoteInput({ value, onChange }) {
  return (
    <input type="text" maxLength={100} value={value ?? ""} onChange={(e) => onChange(e.target.value)}
           aria-label="הערה" />
  );
}

function SaveMessage({ state }) {
  if (!state.message) return null;
  return (
    <span className={state.failed ? "error" : "saved"} role={state.failed ? "alert" : "status"}>
      {state.message}
    </span>
  );
}

function ExceptionRow({ exception, canEdit, onDeleted }) {
  const [draft, setDraft] = useState(exception);
  const path = `/api/closing-exceptions/${exception.date}`;
  const [save, saveState, edited] = useSave(async () =>
    setDraft(await apiPut(path, { closing_time: draft.closing_time, note: draft.note })),
  );
  const [remove, removeState] = useSave(async () => {
    await apiDelete(path);
    onDeleted(exception.date);
  });
  const change = (newDraft) => {
    setDraft(newDraft);
    edited();
  };
  const changed = draft.closing_time !== exception.closing_time || (draft.note ?? "") !== (exception.note ?? "");

  if (!canEdit) {
    return (
      <tr>
        <td>{showDate(exception.date)}</td>
        <td>
          <bdi dir="ltr">{exception.closing_time}</bdi>
        </td>
        <td>{exception.note}</td>
      </tr>
    );
  }
  return (
    <tr>
      <td>{showDate(exception.date)}</td>
      <td>
        <ValueInput kind="time" value={draft.closing_time} label="שעת סגירה"
                    onChange={(closing_time) => change({ ...draft, closing_time })} />
      </td>
      <td>
        <NoteInput value={draft.note} onChange={(note) => change({ ...draft, note })} />
      </td>
      <td className="row-actions">
        {changed && (
          <button type="button" className="primary" onClick={save} disabled={saveState.saving}>
            שמירה
          </button>
        )}
        <button type="button" onClick={remove} disabled={removeState.saving}>
          מחיקה
        </button>
        <SaveMessage state={saveState} />
        {removeState.failed && <span className="error" role="alert">{removeState.message}</span>}
      </td>
    </tr>
  );
}

const EMPTY_EXCEPTION = { date: "", closing_time: "", note: "" };

function AddExceptionRow({ onAdded }) {
  const [draft, setDraft] = useState(EMPTY_EXCEPTION);
  const [add, state, edited] = useSave(async () => {
    onAdded(await apiPost("/api/closing-exceptions", draft));
    setDraft(EMPTY_EXCEPTION);
  });
  const change = (field, value) => {
    setDraft({ ...draft, [field]: value });
    edited();
  };

  return (
    <tr>
      <td>
        <input type="date" value={draft.date} onChange={(e) => change("date", e.target.value)} aria-label="תאריך" />
      </td>
      <td>
        <ValueInput kind="time" value={draft.closing_time} label="שעת סגירה"
                    onChange={(value) => change("closing_time", value)} />
      </td>
      <td>
        <NoteInput value={draft.note} onChange={(value) => change("note", value)} />
      </td>
      <td className="row-actions">
        <button type="button" onClick={add} disabled={state.saving}>
          הוספה
        </button>
        <SaveMessage state={state} />
      </td>
    </tr>
  );
}

// ימים מיוחדים עם שעת סגירה אחרת. השרת מחזיר רק מהיום והלאה.
function ExceptionsCard({ initial, canEdit }) {
  const [exceptions, setExceptions] = useState(initial);
  const added = (exception) =>
    setExceptions((list) => [...list, exception].sort((a, b) => a.date.localeCompare(b.date)));
  const deleted = (date) => setExceptions((list) => list.filter((e) => e.date !== date));

  return (
    <section className="settings-card">
      <div className="settings-card-head">
        <div>
          <h2>ימים מיוחדים – שעת סגירה אחרת</h2>
          <p className="settings-sub">
            ביום שאין לו חריג, הסגירה לפי שעת הסגירה בהגדרות. שעה לפני שעת החיבור בבוקר (למשל 00:30) היא אחרי
            חצות של אותו ערב.
          </p>
        </div>
      </div>
      <table className="settings-table">
        <thead>
          <tr>
            <th>תאריך</th>
            <th>שעת סגירה</th>
            <th>הערה</th>
            {canEdit && <th />}
          </tr>
        </thead>
        <tbody>
          {exceptions.length === 0 && (
            <tr>
              <td colSpan={canEdit ? 4 : 3}>אין ימים מיוחדים. בכל יום הסגירה לפי ההגדרות.</td>
            </tr>
          )}
          {exceptions.map((e) => (
            <ExceptionRow key={e.date} exception={e} canEdit={canEdit} onDeleted={deleted} />
          ))}
          {canEdit && <AddExceptionRow onAdded={added} />}
        </tbody>
      </table>
    </section>
  );
}

// ---------- המסך ----------

// קירור מראש שלומד לבד (אישיו #103): לכל חדר, הזמן שהוא צריך מול הזמן הקבוע. נטען לבד, כדי שכשל לא יפיל את המסך.
function PrecoolLearningCard() {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  useEffect(() => {
    apiGet("/api/precool-learning").then(setData).catch((e) => setError(errorText(e)));
  }, []);

  const learned = (data?.rooms ?? [])
    .filter((r) => r.learned_min !== null)
    .sort((a, b) => Math.abs(b.diff_min ?? 0) - Math.abs(a.diff_min ?? 0));
  const less = learned.filter((r) => r.diff_min < 0).length;
  const more = learned.filter((r) => r.diff_min > 0).length;
  const notYet = (data?.rooms.length ?? 0) - learned.length;
  const diffText = (diff) => (diff === null ? "—" : diff > 0 ? `+${diff}` : `−${Math.abs(diff)}`);
  const diffClass = (diff) => (diff > 0 ? "precool-more" : diff < 0 ? "precool-less" : "");

  return (
    <section className="settings-card">
      <div className="settings-card-head">
        <div>
          <h2>קירור מראש שלומד לבד</h2>
          {data && (
            <p className="settings-sub">
              {data.enabled ? "הלמידה דולקת" : "הלמידה כבויה · כולם מתחילים לפי הזמן הקבוע"}
              {data.precool_today ? "" : " · אין קירור מראש היום, והקבוע הוא של יום חם (BR-02)"}
            </p>
          )}
        </div>
        {learned.length > 0 && (
          <div className="settings-actions">
            <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
              {open ? "הסתרת החדרים" : "הצגת החדרים"}
            </button>
          </div>
        )}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {!data && !error && <p>טוענת...</p>}
      {data && (
        <div className="precool-pills">
          <span className="precool-pill">
            נלמדו {learned.length} חדרים מתוך {data.rooms.length}
          </span>
          {less > 0 && <span className="precool-pill precool-less">{less} צריכים פחות זמן</span>}
          {more > 0 && <span className="precool-pill precool-more">{more} צריכים יותר זמן</span>}
        </div>
      )}
      {open && learned.length > 0 && (
        <>
          <table className="settings-table precool-table">
            <thead>
              <tr>
                <th>חדר</th>
                <th>נלמד (דקות)</th>
                <th>קבוע (דקות)</th>
                <th>הפרש</th>
              </tr>
            </thead>
            <tbody>
              {learned.map((r) => (
                <tr key={r.room_id}>
                  <td>{r.name ? `${r.room_id} ${r.name}` : r.room_id}</td>
                  <td>{r.learned_min}</td>
                  <td>{r.fixed_min}</td>
                  <td className={diffClass(r.diff_min)}>
                    <span dir="ltr">{diffText(r.diff_min)}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {notYet > 0 && (
            <p className="settings-sub">
              {notYet} חדרים עדיין בלי מספיק היסטוריה, ומתחילים לפי הזמן הקבוע
            </p>
          )}
        </>
      )}
    </section>
  );
}

export default function SettingsPage() {
  const { user } = useAuth(); // הטוקן נשלח לבד דרך api.js
  const canEdit = user.role === "caretaker";
  const [data, setData] = useState(null);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    let cancelled = false;
    Promise.all([apiGet("/api/rules"), apiGet("/api/settings"), apiGet("/api/closing-exceptions")])
      .then(([rules, { settings }, exceptions]) => {
        if (!cancelled) setData({ rules, settings, exceptions });
      })
      .catch((error) => {
        if (!cancelled) setLoadError(errorText(error));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (loadError) return <p className="error" role="alert">{loadError}</p>;
  if (!data) return <p>טוענת...</p>;

  return (
    <div className="settings-page">
      <div className="settings-intro">
        <h1>כללים והגדרות</h1>
        <p>
          כך המערכת מחליטה. הערכים כבר מוגדרים לפי האפיון.{" "}
          {canEdit ? 'כדי לשנות, לוחצים "עריכה" בקבוצה.' : "צפייה בלבד. רק אב הבית יכול לשנות."}
        </p>
      </div>
      <Group title="הגדרות" subtitle="שעות, מחיר החשמל ומצב המערכת" canEdit={canEdit}
             items={settingItems(data.settings)} send={sendSetting} view={SettingView}
             edit={SettingEdit} />
      <ExceptionsCard initial={data.exceptions} canEdit={canEdit} />
      <PrecoolLearningCard />
      {PARTS.map(({ part, title, subtitle }) => (
        <Group key={part} title={title} subtitle={subtitle} canEdit={canEdit}
               items={data.rules.filter((r) => r.part === part).map(ruleItem)} send={sendRule} view={RuleView}
               edit={RuleEdit} />
      ))}
    </div>
  );
}
