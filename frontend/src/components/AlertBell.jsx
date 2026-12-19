import { Link } from "react-router-dom";
import { useAlerts } from "../alerts.jsx";
import { Icon } from "./Icons.jsx";

export default function AlertBell() {
  const { unread } = useAlerts();
  return (
    <Link to="/alerts" className="bell" aria-label={`התראות: ${unread} חדשות`}>
      <Icon name="/alerts" size={20} />
      {unread > 0 && <span className="bell-count">{unread}</span>}
    </Link>
  );
}
