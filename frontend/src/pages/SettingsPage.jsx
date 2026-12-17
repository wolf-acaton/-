// מסך הכללים וההגדרות (אישיו #14), כולל חריגים לשעת הסגירה (אישיו #22). כולן צופות, רק אב הבית עורכת.
// השרת בודק את ההרשאה ואת הערכים בעצמו, וההודעה שלו מוצגת ליד השורה.

import { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from "../api.js";
import { useAuth } from "../useAuth.jsx";
import { PARAM_LABELS, REFERENCE_LABELS } from "../settingsLabels.js";

const PARTS = [
  { part: "A", title: "כללי חלק א' – חיסכון בחשמל" },
  { part: "B", title: "כללי חלק ב' – תחזוקה" },
];

function errorText(error) {
  if (!error.status) return "השרת לא זמין. כדאי לנסות שוב בעוד רגע";
  if (error.status >= 500) return "שגיאה בשרת. כדאי לנסות שוב";
  return error.message; // ההודעה בעברית מהשרת
}

// איזה שדה מתאים לערך: לפי הערך השמור (ריק = מספר שעוד לא מולא)
function kindOf(value) {
  if (typeof value === "boolean") return "flag";
  if (typeof value === "string") return "time";
  return "number";
}

function showValue(value) {
  if (typeof value === "boolean") return value ? "כן" : "לא";
  if (value === null) return "—";
  return REFERENCE_LABELS[value] ?? String(value);
}

function ValueInput({ kind, value, onChange }) {
  if (kind === "flag") {
    return <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />;
  }
  if (kind === "time") {
    return <input type="time" value={value} onChange={(e) => onChange(e.target.value)} />;
  }
  const toNumber = (text) => (text === "" ? null : Number(text));
  return (
    <input type="number" step="any" value={value ?? ""} onChange={(e) => onChange(toNumber(e.target.value))} />
  );
}

function Value({ kind, value, editable, onChange }) {
  return editable ? <ValueInput kind={kind} value={value} onChange={onChange} /> : showValue(value);
}

// שמירה של שורה אחת: שולחת לשרת, ומחזיקה את מצב השמירה ואת ההודעה.
// edited() מוחקת את ההודעה כשמשנים את הערך, כדי ש"נשמר" לא יופיע ליד ערך שעוד לא נשמר.
function useSave(send) {
  const [state, setState] = useState({ saving: false, message: "", failed: false });
  const edited = () => setState((s) => ({ ...s, message: "", failed: false }));
  async function save() {
    setState({ saving: true, message: "", failed: false });
    try {
      await send();
      setState({ saving: false, message: "נשמר", failed: false });
    } catch (error) {
      setState({ saving: false, message: errorText(error), failed: true });
    }
  }
  return [save, state, edited];
}

function SaveCell({ save, state }) {
  return (
    <td>
      <button type="button" onClick={save} disabled={state.saving}>
        שמירה
      </button>{" "}
      {state.message && (
        <span className={state.failed ? "error" : "saved"} role={state.failed ? "alert" : "status"}>
          {state.message}
        </span>
      )}
    </td>
  );
}

// שורה עם ערך אחד: הגדרה או שעת סיום של שנתון. send(value) מחזירה את הערך שנשמר.
function SingleValueRow({ label, initial, canEdit, send }) {
  const [value, setValue] = useState(initial);
  const [save, state, edited] = useSave(async () => setValue(await send(value)));
  const change = (newValue) => {
    setValue(newValue);
    edited();
  };
  return (
    <tr>
      <td>{label}</td>
      <td>
        <Value kind={kindOf(initial)} value={value} editable={canEdit} onChange={change} />
      </td>
      {canEdit && <SaveCell save={save} state={state} />}
    </tr>
  );
}

function RuleRow({ rule, canEdit }) {
  const [draft, setDraft] = useState(rule);
  const isEditable = (key) => canEdit && !rule.read_only.includes(key);
  const [save, state, edited] = useSave(async () => {
    const params = Object.fromEntries(Object.entries(draft.params).filter(([key]) => isEditable(key)));
    setDraft(await apiPatch(`/api/rules/${rule.code}`, { params, is_active: draft.is_active }));
  });
  const change = (newDraft) => {
    setDraft(newDraft);
    edited();
  };
  const setParam = (key, value) => change({ ...draft, params: { ...draft.params, [key]: value } });

  return (
    <tr>
      <td>
        <strong>{rule.code}</strong> {rule.name}
        {rule.note && <div className="note">{rule.note}</div>}
      </td>
      <td>
        {rule.is_cancelled ? (
          "בוטל"
        ) : (
          <Value kind="flag" value={draft.is_active} editable={canEdit}
                 onChange={(is_active) => change({ ...draft, is_active })} />
        )}
      </td>
      <td>
        {Object.entries(draft.params).map(([key, value]) => (
          <label key={key} className="param">
            {PARAM_LABELS[key] ?? key}:{" "}
            <Value kind={kindOf(rule.params[key])} value={value} editable={isEditable(key)}
                   onChange={(newValue) => setParam(key, newValue)} />
          </label>
        ))}
      </td>
      {canEdit && (rule.is_cancelled ? <td /> : <SaveCell save={save} state={state} />)}
    </tr>
  );
}

function SettingsTable({ settings, grades, canEdit }) {
  return (
    <table className="settings-table">
      <tbody>
        {settings.map((s) => (
          <SingleValueRow key={s.key} label={s.description} initial={s.value} canEdit={canEdit}
            send={(value) => apiPut(`/api/settings/${s.key}`, { value }).then((saved) => saved.value)} />
        ))}
        {grades.map((g) => (
          <SingleValueRow key={g.id} label={`שעת סיום הלימודים – שנתון ${g.name}`} initial={g.day_end_time}
            canEdit={canEdit}
            send={(day_end_time) =>
              apiPut(`/api/grades/${g.id}/day-end-time`, { day_end_time }).then((saved) => saved.day_end_time)} />
        ))}
      </tbody>
    </table>
  );
}

// "2026-12-18" -> "18.12.2026"
function showDate(isoDate) {
  return isoDate.split("-").reverse().join(".");
}

function NoteInput({ value, onChange }) {
  return <input type="text" maxLength={100} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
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

  return (
    <tr>
      <td>{showDate(exception.date)}</td>
      <td>
        <Value kind="time" value={draft.closing_time} editable={canEdit}
               onChange={(closing_time) => change({ ...draft, closing_time })} />
      </td>
      <td>
        {canEdit ? <NoteInput value={draft.note} onChange={(note) => change({ ...draft, note })} /> : draft.note}
      </td>
      {canEdit && (
        <>
          <SaveCell save={save} state={saveState} />
          <td>
            <button type="button" onClick={remove} disabled={removeState.saving}>
              מחיקה
            </button>{" "}
            {removeState.failed && <span className="error" role="alert">{removeState.message}</span>}
          </td>
        </>
      )}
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
        <input type="date" value={draft.date} onChange={(e) => change("date", e.target.value)} />
      </td>
      <td>
        <ValueInput kind="time" value={draft.closing_time} onChange={(value) => change("closing_time", value)} />
      </td>
      <td>
        <NoteInput value={draft.note} onChange={(value) => change("note", value)} />
      </td>
      <td colSpan={2}>
        <button type="button" onClick={add} disabled={state.saving}>
          הוספה
        </button>{" "}
        {state.message && (
          <span className={state.failed ? "error" : "saved"} role={state.failed ? "alert" : "status"}>
            {state.message}
          </span>
        )}
      </td>
    </tr>
  );
}

// ימים מיוחדים עם שעת סגירה אחרת. השרת מחזיר רק מהיום והלאה.
function ExceptionsTable({ initial, canEdit }) {
  const [exceptions, setExceptions] = useState(initial);
  const added = (exception) =>
    setExceptions((list) => [...list, exception].sort((a, b) => a.date.localeCompare(b.date)));
  const deleted = (date) => setExceptions((list) => list.filter((e) => e.date !== date));

  return (
    <table className="settings-table">
      <thead>
        <tr>
          <th>תאריך</th>
          <th>שעת סגירה</th>
          <th>הערה</th>
          {canEdit && <th colSpan={2} />}
        </tr>
      </thead>
      <tbody>
        {exceptions.length === 0 && (
          <tr>
            <td colSpan={canEdit ? 5 : 3}>אין ימים מיוחדים. בכל יום הסגירה לפי ההגדרות.</td>
          </tr>
        )}
        {exceptions.map((e) => (
          <ExceptionRow key={e.date} exception={e} canEdit={canEdit} onDeleted={deleted} />
        ))}
        {canEdit && <AddExceptionRow onAdded={added} />}
      </tbody>
    </table>
  );
}

function RulesTable({ rules, canEdit }) {
  return (
    <table className="settings-table">
      <thead>
        <tr>
          <th>כלל</th>
          <th>פעיל</th>
          <th>ערכים</th>
          {canEdit && <th />}
        </tr>
      </thead>
      <tbody>
        {rules.map((rule) => (
          <RuleRow key={rule.code} rule={rule} canEdit={canEdit} />
        ))}
      </tbody>
    </table>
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
      .then(([rules, { settings, grades }, exceptions]) => {
        if (!cancelled) setData({ rules, settings, grades, exceptions });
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
    <div>
      <h1>כללים והגדרות</h1>
      {!canEdit && <p>צפייה בלבד. רק אב הבית יכול לשנות.</p>}
      <h2>הגדרות</h2>
      <SettingsTable settings={data.settings} grades={data.grades} canEdit={canEdit} />
      <h2>ימים מיוחדים – שעת סגירה אחרת</h2>
      <p>
        ביום שאין לו חריג, הסגירה לפי שעת הסגירה בהגדרות. שעה לפני שעת החיבור בבוקר (למשל 00:30) היא אחרי
        חצות של אותו ערב.
      </p>
      <ExceptionsTable initial={data.exceptions} canEdit={canEdit} />
      {PARTS.map(({ part, title }) => (
        <section key={part}>
          <h2>{title}</h2>
          <RulesTable rules={data.rules.filter((r) => r.part === part)} canEdit={canEdit} />
        </section>
      ))}
    </div>
  );
}
