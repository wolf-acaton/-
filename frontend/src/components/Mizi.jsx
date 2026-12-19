// מיזי – עוזר הצ'אט של אקלימה (אישיו #101).
// רובוט-מזגן בעיגול בפינה השמאלית התחתונה של כל הדפים. לחיצה פותחת בועת צ'אט, לחיצה נוספת סוגרת.
// מוצג רק לאב הבית ולהנהלה (גם השרת בודק, ומחזיר 403 למזכירה).
// הנורה באנטנה: ירוקה = מחובר ל-AI, אפורה = לא זמין. כשמיזי לא זמין שאר המערכת עובדת כרגיל.
// הציור עצמו נמצא ב-assets/kooli.svg ולא משתנה. העיניים והנורה נצבעות ומונפשות מ-Mizi.css.

import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import kooliSvg from "../assets/kooli.svg?raw";
import { apiGet, apiPost } from "../api.js";
import { errorText } from "../errorText.js";
import { useAuth } from "../useAuth.jsx";
import "./Mizi.css";

export const MIZI_ROLES = ["caretaker", "management"];

const NAME = "מיזי";
const HELLO = "היי, אני מיזי! יש שאלה?"; // הבועה הקטנה ליד הרובוט (#108)
const EXAMPLES = ["איזה מזגן הכי בעייתי?", "למה בחדר 203 היה חם?"]; // קצרות, כדי שייכנסו בשורה אחת

function welcome(name) {
  const first = name?.trim().split(/\s+/)[0];
  return `היי${first ? ` ${first}` : ""}, אני מיזי! אפשר לשאול אותי כל דבר על המזגנים.`;
}
const STATUS_EVERY_MS = 60000;
const HISTORY_SENT = 6; // כמה הודעות קודמות נשלחות, בשביל שאלות המשך ("ומה עם 204?")
const MAX_QUESTION = 400;

// הרובוט המלא, ובכותרת רק הראש (אותו ציור, חתוך בעזרת viewBox)
const FULL_ART = kooliSvg.replace('width="150" height="150" ', "");
const HEAD_ART = kooliSvg
  .replace('width="150" height="150" viewBox="0 0 150 150"', 'viewBox="18 6 114 88"')
  .replace('role="img" aria-label="מיזי"', 'aria-hidden="true"');

function Art({ svg, className }) {
  // הקובץ שלנו, קבוע בקוד – לא קלט של משתמשת
  return <span className={className} dangerouslySetInnerHTML={{ __html: svg }} />;
}

function Sources({ sources }) {
  if (!sources?.length) return null;
  return (
    <div className="mizi-sources">
      <span>מבוסס על:</span>
      {sources.map((s) =>
        s.room && s.kind === "room" ? (
          <Link key={s.label} to={`/rooms/${s.room}`} className="mizi-source">
            {s.label}
          </Link>
        ) : (
          <span key={s.label} className="mizi-source">
            {s.label}
          </span>
        )
      )}
    </div>
  );
}

export default function Mizi() {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [showHello, setShowHello] = useState(true);
  const [status, setStatus] = useState(null); // {available, message}
  const [messages, setMessages] = useState(() => [{ role: "assistant", text: welcome(user?.name) }]);
  const [input, setInput] = useState("");
  const [thinking, setThinking] = useState(false);
  const listRef = useRef(null);
  const inputRef = useRef(null);

  const checkStatus = useCallback(async () => {
    try {
      setStatus(await apiGet("/api/assistant/status"));
    } catch (e) {
      setStatus({ available: false, message: errorText(e) });
    }
  }, []);

  useEffect(() => {
    checkStatus();
    const timer = setInterval(checkStatus, STATUS_EVERY_MS);
    return () => clearInterval(timer);
  }, [checkStatus]);

  useEffect(() => {
    if (!open) return undefined;
    checkStatus();
    inputRef.current?.focus();
    const onKey = (e) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, checkStatus]);

  // ההודעה האחרונה תמיד גלויה
  useEffect(() => {
    const list = listRef.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [messages, thinking, open]);

  async function send(text) {
    const question = text.trim();
    if (!question || thinking) return;
    const history = messages
      .slice(1) // בלי הודעת הפתיחה
      .filter((m) => m.mode !== "error")
      .slice(-HISTORY_SENT)
      .map(({ role, text }) => ({ role, text }));
    setMessages((list) => [...list, { role: "user", text: question }]);
    setInput("");
    setThinking(true);
    try {
      const result = await apiPost("/api/assistant/ask", { question, history });
      setMessages((list) => [
        ...list,
        { role: "assistant", text: result.answer, sources: result.sources, mode: result.mode },
      ]);
      if (result.mode === "offline") checkStatus();
      else if (result.mode === "ai" && !status?.available) setStatus({ available: true });
    } catch (e) {
      setMessages((list) => [...list, { role: "assistant", text: errorText(e), mode: "error" }]);
    } finally {
      setThinking(false);
      inputRef.current?.focus();
    }
  }

  function onSubmit(e) {
    e.preventDefault();
    send(input);
  }

  const available = Boolean(status?.available);
  const stateClass = available ? "is-online" : "is-offline";
  const onlyWelcome = messages.length === 1;

  return (
    <div className={`mizi ${stateClass} ${thinking ? "is-thinking" : ""}`}>
      {open && (
        <section className="mizi-chat" role="dialog" aria-label={`צ'אט עם ${NAME}`}>
          <header className="mizi-head">
            <span className="mizi-face">
              <Art svg={HEAD_ART} className="mizi-head-art" />
            </span>
            <span className="mizi-title">
              <strong>{NAME}</strong>
              <span className="mizi-state" role="status">
                <span className="mizi-dot" />
                {status === null ? "בודק..." : available ? "מחובר" : "לא זמין"}
              </span>
            </span>
            <button type="button" className="mizi-close" onClick={() => setOpen(false)} aria-label="סגירת הצ'אט">
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </header>

          <div className="mizi-messages" ref={listRef} aria-live="polite">
            {messages.map((m, i) => (
              <div key={i} className={`mizi-msg mizi-${m.role} ${m.mode ? `mizi-${m.mode}` : ""}`}>
                <p>{m.text}</p>
                {m.role === "assistant" && <Sources sources={m.sources} />}
              </div>
            ))}

            {status && !available && onlyWelcome && (
              <div className="mizi-notice">
                {NAME} לא מחובר כרגע ל-AI. {status.message} שאר המערכת עובדת כרגיל. אפשר עדיין לשאול, ואראה את
                הנתונים שמצאתי במסד.
              </div>
            )}

            {thinking && (
              <div className="mizi-msg mizi-assistant mizi-typing" aria-label={`${NAME} חושב`}>
                <span />
                <span />
                <span />
              </div>
            )}
          </div>

          {!thinking && (
            <div className="mizi-examples">
              {EXAMPLES.map((q) => (
                <button key={q} type="button" onClick={() => send(q)}>
                  {q}
                </button>
              ))}
            </div>
          )}

          <form className="mizi-input" onSubmit={onSubmit}>
            <input
              ref={inputRef}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="כתבי שאלה..."
              maxLength={MAX_QUESTION}
              aria-label="שאלה למיזי"
            />
            <button type="submit" disabled={!input.trim() || thinking} aria-label="שליחה">
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M20 4L4 11l7 2 2 7z" />
              </svg>
            </button>
          </form>
        </section>
      )}

      <div className="mizi-dock">
        <button
          type="button"
          className="mizi-bot"
          onClick={() => {
            setOpen((o) => !o);
            setShowHello(false);
          }}
          aria-expanded={open}
          aria-label={open ? `סגירת הצ'אט עם ${NAME}` : `פתיחת צ'אט עם ${NAME}`}
          title={available ? NAME : `${NAME} – לא זמין`}
        >
          <Art svg={FULL_ART} className="mizi-bot-art" />
        </button>
        {showHello && !open && (
          <div className="mizi-hello">
            {HELLO}
            <button type="button" onClick={() => setShowHello(false)} aria-label="הסתרת ההודעה">
              ×
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
