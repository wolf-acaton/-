import { useState } from "react";
import { Navigate } from "react-router-dom";
import { useAuth } from "../useAuth.jsx";

function errorText(error) {
  if (error.status === 401) return "שם משתמש או סיסמה שגויים";
  if (!error.status) return "השרת לא זמין. כדאי לנסות שוב בעוד רגע";
  return "הכניסה לא הצליחה. כדאי לנסות שוב";
}

export default function LoginPage() {
  const { loggedIn, login } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);

  // גם מי שכבר מחוברת וגם מי שהתחברה עכשיו עוברות למפת הקומות
  if (loggedIn) return <Navigate to="/" replace />;

  async function handleSubmit(event) {
    event.preventDefault();
    setError("");
    setSending(true);
    try {
      await login(username.trim(), password);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSending(false);
    }
  }

  return (
    <form className="login" onSubmit={handleSubmit}>
      <h1>קונטרול אייר</h1>
      <label>
        שם משתמש
        <input
          name="username"
          autoComplete="username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          required
          autoFocus
        />
      </label>
      <label>
        סיסמה
        <input
          name="password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
        />
      </label>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <button type="submit" disabled={sending}>
        כניסה
      </button>
    </form>
  );
}
