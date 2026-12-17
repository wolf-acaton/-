import { NavLink } from "react-router-dom";
import { menuFor } from "../navigation.js";
import { useAuth } from "../useAuth.jsx";

export default function Sidebar() {
  const { user, logout } = useAuth();
  return (
    <nav className="sidebar">
      <h2>אקלימה</h2>
      {menuFor(user.role).map(({ to, label }) => (
        <NavLink key={to} to={to} end={to === "/"}>
          {label}
        </NavLink>
      ))}
      <hr />
      {/* אחרי היציאה RequireAuth מעביר ל-/login */}
      <button type="button" onClick={logout}>
        יציאה
      </button>
    </nav>
  );
}
