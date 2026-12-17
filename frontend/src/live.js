// עדכון חי מהשרת (אישיו #12). בשביל מפת הקומות (#18) ומסך החדר (#24).
//
// שימוש בקומפוננטה:
//   const { rooms, connected } = useLiveRooms(token);
//   rooms: אובייקט  { "101": {...}, "102": {...} }  שמתעדכן לבד כשמשהו משתנה בשרת.

import { useEffect, useState } from "react";
import { API_URL, apiGet } from "./api.js";

export function liveUrl(token) {
  const wsBase = API_URL.replace(/^http/, "ws");
  return `${wsBase}/api/live?token=${encodeURIComponent(token)}`;
}

export function useLiveRooms(token) {
  const [rooms, setRooms] = useState({});
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!token) return undefined;
    let socket;
    let retry;
    let stopped = false;

    function open() {
      socket = new WebSocket(liveUrl(token));
      socket.onopen = () => setConnected(true);
      socket.onclose = () => {
        if (stopped) return;
        setConnected(false);
        // בודקים אם עדיין מחוברות: אם הטוקן פג, api.js מנתק ועוברים ל-/login.
        // אחרת (למשל השרת נפל לרגע) מתחברים שוב אחרי 3 שניות.
        apiGet("/api/me", { signal: AbortSignal.timeout(5000) })
          .catch(() => {})
          .finally(() => {
            if (!stopped) retry = setTimeout(open, 3000);
          });
      };
      socket.onmessage = (event) => {
        const msg = JSON.parse(event.data);
        if (msg.type === "snapshot") {
          setRooms(Object.fromEntries(msg.rooms.map((r) => [r.id, r])));
        } else if (msg.type === "room_update") {
          setRooms((prev) => ({ ...prev, [msg.room.id]: msg.room }));
        }
      };
    }

    open();
    return () => {
      stopped = true;
      clearTimeout(retry);
      if (socket) socket.close();
    };
  }, [token]);

  return { rooms, connected };
}
