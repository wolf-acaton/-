import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiPost } from "../api.js";
import { errorText } from "../errorText.js";
import { Mark, acRole, temperatureText } from "./RoomCard.jsx";

const ACTIONS = {
  on: "הדלקה",
  off: "כיבוי",
  relay_on: "חיבור חשמל",
  relay_off: "ניתוק חשמל",
};

// רק הפעולות שיעבדו במצב הנוכחי של המזגן.
// relayUnsure: פקודת חשמל שהרכיב בחדר לא ענה עליה. לא ידוע אם בוצעה, אז אפשר גם לחבר וגם לנתק.
function possibleActions(ac, relayUnsure) {
  if (relayUnsure) return [ac.running ? "off" : "on", "relay_on", "relay_off"];
  if (ac.power_connected === false) return ["relay_on"]; // בלי חשמל המזגן לא מגיב לשום פקודה אחרת
  const actions = [ac.running ? "off" : "on"];
  if (ac.can_remote_power) actions.push("relay_off");
  return actions;
}

// פקודה מהלוח גוברת על הכללים עד שעה מסוימת (BR-11), ואחר כך המערכת חוזרת לכללים
function boardCommandText(command) {
  const word = command.action === "on" ? "ההדלקה" : "הכיבוי";
  return `${word} מהלוח בתוקף עד ${command.until.slice(11, 16)}, ואחר כך המערכת חוזרת לכללים`;
}

function resultText(result) {
  if (result.monitoring_only) return "המערכת במצב מעקב בלבד: הפקודה נרשמה ולא נשלחה";
  if (!result.delivered) return "הפקודה נרשמה, אבל הרכיב בחדר לא ענה";
  return "הפקודה נשלחה. המצב יתעדכן אחרי הקריאה הבאה של החיישנים";
}

// כרטיס מזגן במסך החדר. onCommand נקראת אחרי פקודה שהשרת קיבל.
export default function AcControl({ ac, canControl, onCommand }) {
  const [sending, setSending] = useState(false);
  const [message, setMessage] = useState(null); // { text, failed, waiting }
  const [relayUnsure, setRelayUnsure] = useState(false);
  const powerCut = ac.power_connected === false;

  // המצב השתנה, אז ההודעה שמחכים לעדכון כבר לא רלוונטית. הודעות על בעיה נשארות
  useEffect(() => setMessage((m) => (m?.waiting ? null : m)), [ac.running, ac.power_connected]);

  async function send(action) {
    setSending(true);
    setMessage(null);
    try {
      const result = await apiPost(`/api/acs/${ac.id}/command`, { action });
      const unanswered = !result.delivered && !result.monitoring_only;
      setMessage({ text: resultText(result), failed: unanswered, waiting: result.delivered });
      if (result.channel === "relay" && !result.monitoring_only) setRelayUnsure(unanswered);
      onCommand();
    } catch (error) {
      setMessage({ text: errorText(error), failed: true });
    } finally {
      setSending(false);
    }
  }

  const running = ac.running && !powerCut;
  const stateText = powerCut && !relayUnsure ? "מנותק" : running ? "דולק" : "כבוי";
  const stateClass = powerCut && !relayUnsure ? "cut" : running ? "on" : "off";

  return (
    <section className="ac-card">
      <div className="ac-card-head">
        <h3>
          <Link to={`/ac/${encodeURIComponent(ac.tag)}`} title="כרטיס המזגן">
            <bdi>{ac.tag}</bdi>
          </Link>
          {acRole(ac)}
        </h3>
        <span className={`ac-state ac-state-${stateClass}`}>{stateText}</span>
      </div>
      <p className="ac-line">טמפ' ליד המזגן: {temperatureText(ac.temp_near_ac)}</p>
      <p className="ac-line">{ac.status === "ok" ? <span className="ac-ok">תקין</span> : <Mark type={ac.status} />}</p>
      {ac.board_command && <p className="ac-line">{boardCommandText(ac.board_command)}</p>}

      {canControl && (
        <div className="ac-buttons">
          {possibleActions(ac, relayUnsure).map((action) => (
            <button
              key={action}
              type="button"
              className={action === "on" ? "primary" : undefined}
              disabled={sending}
              onClick={() => send(action)}
            >
              {ACTIONS[action]}
            </button>
          ))}
        </div>
      )}
      {message && (
        <p className={message.failed ? "error" : "saved"} role={message.failed ? "alert" : "status"}>
          {message.text}
        </p>
      )}
    </section>
  );
}
