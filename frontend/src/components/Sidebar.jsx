import { NavLink } from "react-router-dom";
import { ROLE_LABELS, menuGroupsFor } from "../navigation.js";
import { useAuth } from "../useAuth.jsx";
import { Icon, Logo } from "./Icons.jsx";

export default function Sidebar() {
  const { user, logout } = useAuth();
  return (
    <nav className="sidebar" aria-label="תפריט ראשי">
      <div className="brand">
        <span className="brand-logo">
          <Logo />
        </span>
        <span>
          <strong>אקלימה</strong>
          <small>סמינר וולף</small>
        </span>
      </div>
      {menuGroupsFor(user.role).map((group) => (
        <div key={group.id} className="menu-group">
          {group.label && <div className="menu-label">{group.label}</div>}
          {group.items.map(({ to, label }) => (
            <NavLink key={to} to={to} end={to === "/"}>
              <Icon name={to} />
              {label}
            </NavLink>
          ))}
        </div>
      ))}
      <div className="who">
        <span className="avatar" aria-hidden="true">
          {user.name.slice(0, 2)}
        </span>
        <span className="who-name">
          <strong>{user.name}</strong>
          <small>{ROLE_LABELS[user.role]}</small>
        </span>
        {/* אחרי היציאה RequireAuth מעביר ל-/login */}
        <button type="button" className="logout" onClick={logout} aria-label="יציאה" title="יציאה">
          <Icon name="logout" />
        </button>
      </div>
    </nav>
  );
}
