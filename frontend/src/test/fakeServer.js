// שרת מדומה לבדיקות: fetch מחזיר את מה שהבדיקה הגדירה, בלי שרת אמיתי.
import { vi } from "vitest";

export function jsonResponse(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body };
}

// routes: { "/api/login": (options) => jsonResponse(...) }
export function fakeServer(routes) {
  const fetchMock = vi.fn(async (url, options = {}) => {
    const path = new URL(url).pathname;
    const handler = routes[path];
    if (!handler) return jsonResponse(404, { detail: "לא קיים" });
    return handler(options);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

// השרת לא עונה בכלל (fetch נכשל, כמו כשאין חיבור)
export function serverDown() {
  vi.stubGlobal("fetch", vi.fn(async () => {
    throw new TypeError("Failed to fetch");
  }));
}
