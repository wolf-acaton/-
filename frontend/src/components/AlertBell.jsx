import { Link } from "react-router-dom";
import { useAlerts } from "../alerts.jsx";

export default function AlertBell() {
  const { unread } = useAlerts();
  return (
    <Link to="/alerts" className="bell" aria-label={`התראות: ${unread} חדשות`}>
      🔔
      {unread > 0 && <span className="bell-count">{unread}</span>}
    </Link>
  );
}
