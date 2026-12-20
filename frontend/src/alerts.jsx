import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { apiGet, apiPost } from "./api.js";
import { liveUrl } from "./live.js";

export const ALERT_LABELS = {
  empty_room: "חדר ריק",
  board_command_expired: "חדר ריק: תוקף הפקודה מהלוח נגמר",
  stayed_after_lessons: "בנות נשארו אחרי השיעור האחרון",
  presence_no_lesson: "נוכחות בלי שיעור",
  command_failed: "פקודה לא בוצעה",
  fault_suspect: "חשד לתקלה",
  sensor_fault: "תקלת חיישן",
  fault_closed: "תקלה נסגרה",
  fault_reminder: "תזכורת על תקלה",
  cleaning_due: "הגיע זמן ניקוי",
  room_all_faulty: "כל המזגנים בחדר תקולים",
};

// סימון "דחוף" ליד התראה דחופה (#46), באותו מראה בחלון הקופץ ובטבלה
export function UrgentBadge({ alert }) {
  return alert.is_urgent ? <span className="urgent-badge">דחוף</span> : null;
}

export const URGENT_TYPES = new Set([
  "empty_room",
  "fault_suspect",
  "sensor_fault",
  "room_all_faulty",
  "command_failed",
  "night_off_unverified",
  "timetable_unavailable",
  "presence_sensor_silent",
  "repair_failed",
]);

export function isUrgentType(alert) {
  return alert.is_urgent || URGENT_TYPES.has(alert.type);
}

export function alertLabel(type) {
  return ALERT_LABELS[type] || "התראה";
}

const AlertsContext = createContext(null);

const MAX_TOASTS = 2;
const TOAST_MS = 8000;
const SOUND_GAP_MS = 10000;

export function AlertsProvider({ token, children }) {
  const [unread, setUnread] = useState(0);
  const [popups, setPopups] = useState([]);
  const [toasts, setToasts] = useState([]);
  const [version, setVersion] = useState(0);
  const lastSound = useRef(0);

  const refreshUnread = useCallback(() => {
    apiGet("/api/alerts/unread-count")
      .then((data) => setUnread(data.unread))
      .catch(() => {});
  }, []);

  const changed = useCallback(() => {
    refreshUnread();
    setVersion((v) => v + 1);
  }, [refreshUnread]);

  // התראה שלא צריך להחליט עליה: הודעה קטנה בפינה (#108). מוצגות רק שתי האחרונות, השאר נספרות ב"ועוד".
  // כל הודעה נעלמת אחרי TOAST_MS, והיא נשארת ברשימה במסך ההתראות ובפעמון.
  // צליל אחד לכל רצף, לא לכל התראה.
  const addToast = useCallback((alert) => {
    setToasts((prev) => [...prev, alert]);
    if (Date.now() - lastSound.current > SOUND_GAP_MS) {
      lastSound.current = Date.now();
      playAlertSound(false);
    }
  }, []);

  useEffect(() => {
    if (toasts.length === 0) return undefined;
    const oldest = Math.min(...toasts.map((t) => t.shownAt));
    const timer = setTimeout(
      () =>
        setToasts((prev) =>
          prev.filter((t) => Date.now() - t.shownAt < TOAST_MS),
        ),
      Math.max(0, oldest + TOAST_MS - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [toasts]);

  const closeToast = useCallback(
    async (alertId) => {
      setToasts((prev) => prev.filter((a) => a.id !== alertId));
      await apiPost(`/api/alerts/${alertId}/read`, {}).catch(() => {});
      changed();
    },
    [changed],
  );

  const clearToasts = useCallback(() => setToasts([]), []);

  useEffect(() => {
    if (!token) return undefined;
    refreshUnread();
    let socket;
    let retry;
    let stopped = false;

    function open() {
      socket = new WebSocket(liveUrl(token));
      socket.onclose = () => {
        if (!stopped) retry = setTimeout(open, 3000);
      };
      socket.onmessage = (event) => {
        const msg = JSON.parse(event.data);
        if (msg.type === "alert") {
          const alert = { ...msg.alert, shownAt: Date.now() };
          if (alert.needs_response || isUrgentType(alert)) {
            setPopups((prev) => [...prev, alert]);
          } else {
            addToast(alert);
          }
          changed();
        }
      };
    }

    open();
    return () => {
      stopped = true;
      clearTimeout(retry);
      if (socket) socket.close();
    };
  }, [token, refreshUnread, changed, addToast]);

  const closePopup = useCallback(
    async (alertId) => {
      setPopups((prev) => prev.filter((a) => a.id !== alertId));
      await apiPost(`/api/alerts/${alertId}/read`, {}).catch(() => {});
      changed();
    },
    [changed],
  );

  const respond = useCallback(
    async (alertId, choice) => {
      const close = () => {
        setPopups((prev) => prev.filter((a) => a.id !== alertId));
        changed();
      };
      try {
        const result = await apiPost(`/api/alerts/${alertId}/respond`, {
          choice,
        });
        close();
        return result;
      } catch (error) {
        if (error.status === 409) close(); // מישהי אחרת כבר ענתה. מה שהיא בחרה מופיע במסך ההתראות
        throw error;
      }
    },
    [changed],
  );

  const markAllRead = useCallback(
    async (alertIds) => {
      await Promise.all(
        alertIds.map((id) => apiPost(`/api/alerts/${id}/read`, {})),
      );
      changed();
    },
    [changed],
  );

  const markRead = useCallback(
    async (alertId) => {
      await apiPost(`/api/alerts/${alertId}/read`, {});
      changed();
    },
    [changed],
  );

  const value = {
    unread,
    popups,
    toasts: toasts.slice(-MAX_TOASTS),
    extra: Math.max(0, toasts.length - MAX_TOASTS),
    version,
    closePopup,
    closeToast,
    clearToasts,
    respond,
    markRead,
    markAllRead,
  };
  return (
    <AlertsContext.Provider value={value}>{children}</AlertsContext.Provider>
  );
}

export function useAlerts() {
  return useContext(AlertsContext);
}

// urgent: צליל ארוך וגבוה יותר, כדי שיהיה ברור שזו התראה דחופה (#46)
export function playAlertSound(urgent = false) {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const starts = urgent ? [0, 0.35, 0.7, 1.05] : [0, 0.35];
    starts.forEach((start) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.frequency.value = urgent ? 1175 : 880;
      gain.gain.setValueAtTime(0.2, ctx.currentTime + start);
      gain.gain.exponentialRampToValueAtTime(
        0.001,
        ctx.currentTime + start + 0.3,
      );
      osc.connect(gain).connect(ctx.destination);
      osc.start(ctx.currentTime + start);
      osc.stop(ctx.currentTime + start + 0.3);
    });
    setTimeout(() => ctx.close(), 1600);
  } catch {
    return;
  }
}
