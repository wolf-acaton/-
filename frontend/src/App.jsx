import { useEffect, useState } from "react";

const API_URL = "http://localhost:8000";

export default function App() {
  const [status, setStatus] = useState("בודקת חיבור לשרת...");

  useEffect(() => {
    fetch(`${API_URL}/api/health`)
      .then((res) => res.json())
      .then((data) => setStatus(data.status === "ok" ? "השרת מחובר ✅" : "תשובה לא צפויה מהשרת"))
      .catch(() => setStatus("אין חיבור לשרת ❌"));
  }, []);

  return (
    <main style={{ fontFamily: "Arial, sans-serif", padding: "2rem" }}>
      <h1>אקלימה</h1>
      <p>מערכת חכמה לניהול המזגנים בסמינר</p>
      <p>{status}</p>
    </main>
  );
}
