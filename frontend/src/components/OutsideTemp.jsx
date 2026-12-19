// הטמפרטורה בחוץ עכשיו, לפי התחזית שהשרת כבר מושך (#20). בפס העליון (#108).
// כשאין תחזית לשעה הזאת, או שהבקשה נכשלה, לא מציגים כלום.

import { useEffect, useState } from "react";
import { apiGet } from "../api.js";
import { Icon } from "./Icons.jsx";

const REFRESH_MS = 10 * 60 * 1000;

export default function OutsideTemp() {
  const [temp, setTemp] = useState(null);

  useEffect(() => {
    let alive = true;
    const load = () =>
      apiGet("/api/weather")
        .then((data) => alive && setTemp(data.outside_now ?? null))
        .catch(() => alive && setTemp(null));
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);

  if (temp === null) return null;
  return (
    <span className="chip">
      <Icon name="sun" size={16} />
      בחוץ {Math.round(temp)}°
    </span>
  );
}
