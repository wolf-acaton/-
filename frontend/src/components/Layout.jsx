import { Outlet } from "react-router-dom";
import Sidebar from "./Sidebar.jsx";
import ServerStatus from "./ServerStatus.jsx";
import OutsideTemp from "./OutsideTemp.jsx";
import AlertBell from "./AlertBell.jsx";
import AlertPopup from "./AlertPopup.jsx";
import AlertToasts from "./AlertToasts.jsx";
import Mizi, { MIZI_ROLES } from "./Mizi.jsx";
import { canOpen } from "../navigation.js";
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
        <div className="content">
          {/* הפס העליון (#108): מזג האוויר, החיבור לשרת וההתראות. שם המשתמשת בתחתית התפריט */}
          <header className="header">
            <span className="header-tools">
              <OutsideTemp />
              <ServerStatus />
              {showAlerts && <AlertBell />}
            </span>
          </header>
          <main className="main">
            <Outlet />
          </main>
        </div>
      </div>
      {showAlerts && <AlertToasts />}
      {showAlerts && <AlertPopup />}
      {showMizi && <Mizi key={user.id} />}
    </AlertsProvider>
  );
}
