import { useEffect, useState } from "react";
import { apiGet } from "../api.js";

export default function ServerStatus() {
  const [connected, setConnected] = useState(null);

  useEffect(() => {
    apiGet("/api/health")
      .then((data) => setConnected(data.status === "ok"))
      .catch(() => setConnected(false));
  }, []);

  if (connected === null) return <span>בודקת חיבור...</span>;
  return <span>{connected ? "השרת מחובר ✅" : "אין חיבור לשרת ❌"}</span>;
}
