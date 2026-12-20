import { useEffect, useState } from "react";
import { apiGet, apiPost, apiPut } from "../api.js";
import { ROLE_LABELS } from "../navigation.js";
import { useAuth } from "../useAuth.jsx";

const EMPTY_FORM = { name: "", username: "", password: "", role: "secretary", grade_id: "", email: "" };

function RoleAndGrade({ role, gradeId, grades, onRole, onGrade, lockRole }) {
  return (
    <>
      <select value={role} onChange={(e) => onRole(e.target.value)} disabled={lockRole}>
        {Object.entries(ROLE_LABELS).map(([value, label]) => (
          <option key={value} value={value}>{label}</option>
        ))}
      </select>{" "}
      {role === "secretary" && (
        <select value={gradeId ?? ""} onChange={(e) => onGrade(e.target.value)}>
          <option value="">בחירת שנתון</option>
          {grades.map((g) => (
            <option key={g.id} value={g.id}>שנתון {g.name}</option>
          ))}
        </select>
      )}
    </>
  );
}

function NewUserForm({ grades, onCreated }) {
  const [form, setForm] = useState(EMPTY_FORM);
  const [message, setMessage] = useState(null);
  const set = (field) => (value) => setForm((f) => ({ ...f, [field]: value }));

  async function submit(e) {
    e.preventDefault();
    setMessage(null);
    try {
      const user = await apiPost("/api/users", {
        ...form,
        grade_id: form.role === "secretary" && form.grade_id ? Number(form.grade_id) : null,
      });
      setForm(EMPTY_FORM);
      setMessage({ ok: true, text: `${user.name} נוספה. אפשר להתחבר עם ${user.username}` });
      onCreated();
    } catch (err) {
      setMessage({ ok: false, text: err.message });
    }
  }

  return (
    <form onSubmit={submit} className="user-form">
      <h2>משתמשת חדשה</h2>
      <label>
        שם <input value={form.name} onChange={(e) => set("name")(e.target.value)} required />
      </label>{" "}
      <label>
        שם משתמשת <input dir="ltr" value={form.username} onChange={(e) => set("username")(e.target.value)} required />
      </label>{" "}
      <label>
        סיסמה ראשונה <input dir="ltr" type="password" value={form.password}
          onChange={(e) => set("password")(e.target.value)} required />
      </label>{" "}
      <RoleAndGrade role={form.role} gradeId={form.grade_id} grades={grades}
        onRole={set("role")} onGrade={set("grade_id")} />{" "}
      <label>
        מייל להתראות דחופות <input dir="ltr" type="email" value={form.email}
          onChange={(e) => set("email")(e.target.value)} placeholder="לא חובה" />
      </label>{" "}
      <button type="submit">הוספה</button>
      {message && <p className={message.ok ? "saved" : "error"} role="status">{message.text}</p>}
    </form>
  );
}

function UserRow({ user, grades, isMe, onSaved }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(null);
  const [message, setMessage] = useState(null);

  function startEdit() {
    setDraft({ name: user.name, role: user.role, grade_id: user.grade_id ?? "", email: user.email ?? "", password: "" });
    setMessage(null);
    setEditing(true);
  }

  async function send(changes, after) {
    setMessage(null);
    try {
      await apiPut(`/api/users/${user.id}`, changes);
      if (after) after();
      onSaved();
    } catch (err) {
      setMessage(err.message);
    }
  }

  function save() {
    const changes = {
      name: draft.name,
      role: draft.role,
      grade_id: draft.role === "secretary" && draft.grade_id ? Number(draft.grade_id) : null,
      email: draft.email,
    };
    if (draft.password) changes.password = draft.password;
    send(changes, () => setEditing(false));
  }

  if (editing) {
    return (
      <tr>
        <td><input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></td>
        <td dir="ltr">{user.username}</td>
        <td colSpan={2}>
          <RoleAndGrade role={draft.role} gradeId={draft.grade_id} grades={grades} lockRole={isMe}
            onRole={(role) => setDraft({ ...draft, role })}
            onGrade={(grade_id) => setDraft({ ...draft, grade_id })} />
        </td>
        <td>
          <input dir="ltr" type="email" placeholder="מייל (לא חובה)" value={draft.email}
            onChange={(e) => setDraft({ ...draft, email: e.target.value })} />
        </td>
        <td>
          <input dir="ltr" type="password" placeholder="סיסמה חדשה (לא חובה)" value={draft.password}
            onChange={(e) => setDraft({ ...draft, password: e.target.value })} />
        </td>
        <td>
          <button onClick={save}>שמירה</button>{" "}
          <button onClick={() => setEditing(false)}>ביטול</button>
          {message && <span className="error" role="alert"> {message}</span>}
        </td>
      </tr>
    );
  }

  return (
    <tr className={user.is_active ? "" : "inactive"}>
      <td>{user.name}{isMe && " (אני)"}</td>
      <td dir="ltr">{user.username}</td>
      <td>{ROLE_LABELS[user.role]}</td>
      <td>{user.grade_name ? `שנתון ${user.grade_name}` : ""}</td>
      <td dir="ltr">{user.email ?? ""}</td>
      <td>{user.is_active ? "פעילה" : "מושבתת"}</td>
      <td>
        <button onClick={startEdit}>עריכה</button>{" "}
        {!isMe && (
          <button onClick={() => send({ is_active: !user.is_active })}>
            {user.is_active ? "השבתה" : "החזרה לפעילות"}
          </button>
        )}
        {message && <span className="error" role="alert"> {message}</span>}
      </td>
    </tr>
  );
}

export default function UsersPage() {
  const { user: me } = useAuth();
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  function load() {
    apiGet("/api/users")
      .then(setData)
      .catch((e) => setError(e.message));
  }

  useEffect(load, []);

  if (!data) return error ? <p className="error">{error}</p> : <p>טוענת...</p>;

  return (
    <div>
      <h1>משתמשים</h1>
      <table className="settings-table">
        <thead>
          <tr>
            <th>שם</th>
            <th>שם משתמשת</th>
            <th>תפקיד</th>
            <th>שנתון</th>
            <th>מייל</th>
            <th>מצב</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {data.users.map((u) => (
            <UserRow key={u.id} user={u} grades={data.grades} isMe={u.id === me.id} onSaved={load} />
          ))}
        </tbody>
      </table>
      <NewUserForm grades={data.grades} onCreated={load} />
    </div>
  );
}
