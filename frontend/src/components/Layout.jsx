import { Outlet } from "react-router-dom";
import Sidebar from "./Sidebar.jsx";
import ServerStatus from "./ServerStatus.jsx";
import AlertBell from "./AlertBell.jsx";
import AlertPopup from "./AlertPopup.jsx";
import Mizi, { MIZI_ROLES } from "./Mizi.jsx";
import { ROLE_LABELS, canOpen } from "../navigation.js";
import { useAuth } from "../useAuth.jsx";
import { AlertsProvider } from "../alerts.jsx";

export default function Layout() {
  const { user, token } = useAuth();
  const showAlerts = canOpen("/alerts", user.role);
  const showMizi = MIZI_ROLES.includes(user.role); // עוזר הצ'אט (#101): אב הבית וההנהלה
  return (
    <AlertsProvider token={showAlerts ? token : null}>
      <div className="app">
        <Sidebar />
        <main className="main">
          <div className="header">
            <span>
              <strong>{user.name}</strong> | {ROLE_LABELS[user.role]}
            </span>
            <span className="header-tools">
              {showAlerts && <AlertBell />}
              <ServerStatus />
            </span>
          </div>
          <Outlet />
        </main>
      </div>
      {showAlerts && <AlertPopup />}
      {showMizi && <Mizi key={user.id} />}
    </AlertsProvider>
  );
}
