export const API_URL = "http://localhost:8000";

// useAuth.jsx מחבר לכאן את ההתחברות, כדי שהקובץ הזה לא יקרא ל-localStorage בעצמו.
let getToken = () => null;
let onUnauthorized = () => {};

export function setTokenSource(fn) {
  getToken = fn;
}

export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn;
}

async function request(path, options = {}) {
  const token = getToken();
  const headers = { ...options.headers };
  if (token) headers.Authorization = `Bearer ${token}`;

  const res = await fetch(`${API_URL}${path}`, { ...options, headers });
  if (!res.ok) {
    // מנתקים רק אם זו עדיין אותה התחברות, ולא תשובה שהתעכבה מהתחברות קודמת
    if (res.status === 401 && token === getToken()) onUnauthorized();
    const error = new Error(`Request failed: ${res.status}`);
    error.status = res.status; // כשאין status, השרת לא ענה בכלל
    throw error;
  }
  return res.json();
}

export function apiGet(path, options) {
  return request(path, options);
}

export function apiPost(path, body) {
  return request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
