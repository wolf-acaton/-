import { Outlet } from "react-router-dom";
import Sidebar from "./Sidebar.jsx";
import ServerStatus from "./ServerStatus.jsx";

export default function Layout() {
  return (
    <div className="app">
      <Sidebar />
      <main className="main">
        <div className="header">
          <span />
          <ServerStatus />
        </div>
        <Outlet />
      </main>
    </div>
  );
}
