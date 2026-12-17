// עדכון חי מהשרת (אישיו #12). בשביל מפת הקומות (#18) ומסך החדר (#24).
//
// שימוש בקומפוננטה:
//   const { rooms, connected } = useLiveRooms(token);
//   rooms: אובייקט  { "101": {...}, "102": {...} }  שמתעדכן לבד כשמשהו משתנה בשרת.

import { useEffect, useState } from "react";
import { API_URL } from "./api.js";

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
        setConnected(false);
        if (!stopped) retry = setTimeout(open, 3000); // מתחברים שוב אחרי 3 שניות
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
