import { Outlet } from "react-router-dom";
import Sidebar from "./Sidebar.jsx";
import ServerStatus from "./ServerStatus.jsx";
import { ROLE_LABELS } from "../navigation.js";
import { useAuth } from "../useAuth.jsx";

export default function Layout() {
  const { user } = useAuth();
  return (
    <div className="app">
      <Sidebar />
      <main className="main">
        <div className="header">
          <span>
            <strong>{user.name}</strong> | {ROLE_LABELS[user.role]}
          </span>
          <ServerStatus />
        </div>
        <Outlet />
      </main>
    </div>
  );
}
