import { useEffect, useState } from "react";
import { apiGet } from "../api.js";

export default function ServerStatus() {
  const [connected, setConnected] = useState(null);

  useEffect(() => {
    apiGet("/api/health")
      .then((data) => setConnected(data.status === "ok"))
      .catch(() => setConnected(false));
  }, []);

  if (connected === null) return <span className="chip">בודקת חיבור...</span>;
  return (
    <span className="chip">
      <span className={`status-dot ${connected ? "ok" : "bad"}`} aria-hidden="true" />
      {connected ? "השרת מחובר" : "אין חיבור לשרת"}
    </span>
  );
}
