import { Link } from "react-router-dom";
import { useAlerts } from "../alerts.jsx";
import { Icon } from "./Icons.jsx";

export default function AlertBell() {
  const { unread, soundOff, toggleSound } = useAlerts();
  return (
    <>
      {/* השתקת הצליל של ההתראות (#121). ההתראות עצמן ממשיכות להופיע */}
      <button
        type="button"
        className="bell"
        onClick={toggleSound}
        aria-pressed={soundOff}
        aria-label={soundOff ? "הצליל מושתק. לחיצה מחזירה אותו" : "השתקת הצליל של ההתראות"}
        title={soundOff ? "הצליל מושתק" : "השתקת הצליל"}
      >
        <Icon name={soundOff ? "sound-off" : "sound"} size={20} />
      </button>
      <Link to="/alerts" className="bell" aria-label={`התראות: ${unread} חדשות`}>
        <Icon name="/alerts" size={20} />
        {unread > 0 && <span className="bell-count">{unread}</span>}
      </Link>
    </>
  );
}
