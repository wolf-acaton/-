// נתונים מהשרת שנטענים שוב כל חצי דקה, או מיד אחרי reload(). משמש את מסך התקלות (#27) ואת תצוגת המזכירה וההנהלה (#44).

import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet } from "./api.js";
import { errorText } from "./errorText.js";

const REFRESH_MS = 30000;

export function usePolling(path) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const lastRequest = useRef(0);

  const reload = useCallback(async () => {
    const request = ++lastRequest.current;
    const isCurrent = () => request === lastRequest.current; // תשובה שהתעכבה לא דורסת חדשה
    try {
      const result = await apiGet(path);
      if (!isCurrent()) return;
      setData(result);
      setError("");
    } catch (e) {
      if (isCurrent()) setError(errorText(e));
    }
  }, [path]);

  useEffect(() => {
    reload();
    const timer = setInterval(reload, REFRESH_MS);
    return () => {
      clearInterval(timer);
      // lastRequest הוא מונה ולא אלמנט ב-DOM: מקדמים אותו כדי שתשובה שתגיע אחרי היציאה תידחה
      // eslint-disable-next-line react-hooks/exhaustive-deps
      lastRequest.current++;
    };
  }, [reload]);

  return { data, error, reload };
}
