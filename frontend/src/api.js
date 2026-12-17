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
    const error = new Error(await errorMessage(res));
    error.status = res.status; // כשאין status, השרת לא ענה בכלל
    throw error;
  }
  return res.json();
}

// ההודעה בעברית שהשרת מחזיר ב-detail, אם יש כזאת
async function errorMessage(res) {
  const body = await res.json().catch(() => null);
  return typeof body?.detail === "string" ? body.detail : `Request failed: ${res.status}`;
}

function sendJson(method, path, body) {
  return request(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function apiGet(path, options) {
  return request(path, options);
}

export function apiPost(path, body) {
  return sendJson("POST", path, body);
}

export function apiPut(path, body) {
  return sendJson("PUT", path, body);
}

export function apiPatch(path, body) {
  return sendJson("PATCH", path, body);
}

export function apiDelete(path) {
  return request(path, { method: "DELETE" });
}
