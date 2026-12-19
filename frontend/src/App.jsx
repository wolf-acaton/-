import { Routes, Route } from "react-router-dom";
import Layout from "./components/Layout.jsx";
import { RequireAuth, RequireRole } from "./components/RequireAuth.jsx";
import LoginPage from "./pages/LoginPage.jsx";
import FloorMapPage from "./pages/FloorMapPage.jsx";
import RoomPage from "./pages/RoomPage.jsx";
import AlertsPage from "./pages/AlertsPage.jsx";
import SavingsPage from "./pages/SavingsPage.jsx";
import FaultsPage from "./pages/FaultsPage.jsx";
import AcCardPage from "./pages/AcCardPage.jsx";
import CleaningPage from "./pages/CleaningPage.jsx";
import MaintenanceReportPage from "./pages/MaintenanceReportPage.jsx";
import OverviewPage from "./pages/OverviewPage.jsx";
import SettingsPage from "./pages/SettingsPage.jsx";
import UsersPage from "./pages/UsersPage.jsx";
import NotFoundPage from "./pages/NotFoundPage.jsx";

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<RequireAuth />}>
        <Route element={<Layout />}>
          <Route element={<RequireRole />}>
            <Route path="/" element={<FloorMapPage />} />
            <Route path="/rooms/:id" element={<RoomPage />} />
            <Route path="/alerts" element={<AlertsPage />} />
            <Route path="/savings" element={<SavingsPage />} />
            <Route path="/faults" element={<FaultsPage />} />
            <Route path="/ac" element={<AcCardPage />} />
            <Route path="/ac/:id" element={<AcCardPage />} />
            <Route path="/cleaning" element={<CleaningPage />} />
            <Route path="/maintenance-report" element={<MaintenanceReportPage />} />
            <Route path="/overview" element={<OverviewPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/users" element={<UsersPage />} />
          </Route>
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Route>
    </Routes>
  );
}
