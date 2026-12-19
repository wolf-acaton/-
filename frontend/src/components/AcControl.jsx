import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiPost } from "../api.js";
import { errorText } from "../errorText.js";
import { AcPower, Mark, temperatureText } from "./RoomCard.jsx";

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

  return (
    <section className="ac-card">
      <h3>
        <Link to={`/ac/${encodeURIComponent(ac.tag)}`} title="כרטיס המזגן">
          <bdi>{ac.tag}</bdi>
        </Link>{" "}
        ({ac.is_main ? "ראשי" : "משני"})
      </h3>
      <div>
        מצב: <AcPower running={ac.running && !powerCut} />
        {powerCut && !relayUnsure && " (מנותק מהחשמל)"}
      </div>
      <div>טמפרטורה ליד המזגן: {temperatureText(ac.temp_near_ac)}</div>
      <div>תקינות: {ac.status === "ok" ? "תקין" : <Mark type={ac.status} />}</div>
      {ac.board_command && <div>{boardCommandText(ac.board_command)}</div>}

      {canControl && (
        <div className="ac-buttons">
          {possibleActions(ac, relayUnsure).map((action) => (
            <button key={action} type="button" disabled={sending} onClick={() => send(action)}>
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
