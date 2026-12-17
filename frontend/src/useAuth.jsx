// ההתחברות (אישיו #15). זה הקובץ היחיד שניגש ל-localStorage.
//
// שימוש במסך אחר:
//   import { useAuth } from "../useAuth.jsx";
//   const { user, token } = useAuth();
//   user: { id, name, username, role, grade_id }
//   עדכון חי:  const { rooms } = useLiveRooms(token);
//
// בקשות לשרת: apiGet / apiPost מ-api.js שולחות את הטוקן לבד.

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { apiGet, apiPost, setTokenSource, setUnauthorizedHandler } from "./api.js";

export const TOKEN_KEY = "aklima_token";
export const USER_KEY = "aklima_user";

const CHECK_TIMEOUT_MS = 5000; // כמה זמן מחכים לשרת בבדיקה שבטעינה

function readSession() {
  try {
    const token = localStorage.getItem(TOKEN_KEY);
    const user = JSON.parse(localStorage.getItem(USER_KEY));
    return { token, user };
  } catch {
    return { token: null, user: null }; // הפרטים השמורים לא תקינים
  }
}

setTokenSource(() => localStorage.getItem(TOKEN_KEY));

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [session, setSession] = useState(readSession);
  const [checking, setChecking] = useState(Boolean(session.token));

  const saveSession = useCallback((token, user) => {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(USER_KEY, JSON.stringify(user));
    setSession({ token, user });
  }, []);

  const logout = useCallback(() => {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    setSession({ token: null, user: null });
  }, []);

  async function login(username, password) {
    const data = await apiPost("/api/login", { username, password });
    saveSession(data.token, data.user);
  }

  // בטעינת האתר: בודקים מול השרת שההתחברות השמורה עדיין בתוקף
  useEffect(() => {
    setUnauthorizedHandler(logout);
    const { token } = readSession();
    if (!token) return undefined;
    let cancelled = false;
    apiGet("/api/me", { signal: AbortSignal.timeout(CHECK_TIMEOUT_MS) })
      .then((user) => {
        // אם בינתיים יצאו או התחברו בלשונית אחרת, לא מחזירים את ההתחברות הישנה
        if (!cancelled && readSession().token === token) saveSession(token, user);
      })
      .catch(() => {
        // 401 כבר ניתק דרך api.js. כשהשרת לא זמין נשארים מחוברות עם הפרטים השמורים.
      })
      .finally(() => {
        if (!cancelled) setChecking(false);
      });
    return () => {
      cancelled = true;
    };
  }, [logout, saveSession]);

  // כניסה או יציאה בלשונית אחרת של הדפדפן מתעדכנת גם כאן
  useEffect(() => {
    const sync = () => setSession(readSession());
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);

  if (checking) return <p className="checking">בודקת התחברות...</p>;

  const loggedIn = Boolean(session.token && session.user);
  return (
    <AuthContext.Provider value={{ ...session, loggedIn, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}
