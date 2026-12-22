import { useState } from "react";
import { NavLink } from "react-router-dom";
import { ROLE_LABELS, menuGroupsFor } from "../navigation.js";
import { useAuth } from "../useAuth.jsx";
import { Icon, Logo } from "./Icons.jsx";
import ChangePasswordPopup from "./ChangePasswordPopup.jsx";

export default function Sidebar() {
  const { user, logout } = useAuth();
  const [changingPassword, setChangingPassword] = useState(false);
  return (
    <nav className="sidebar" aria-label="תפריט ראשי">
      <div className="brand">
        <span className="brand-logo">
          <Logo />
        </span>
        <span>
          <strong>קונטרול אייר</strong>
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
        {/* החלפת סיסמה אישית, לא חובה, זמינה לכולן (#126) */}
        <button
          type="button"
          className="change-password"
          onClick={() => setChangingPassword(true)}
          aria-label="החלפת סיסמה"
          title="החלפת סיסמה"
        >
          <Icon name="key" />
        </button>
        {/* אחרי היציאה RequireAuth מעביר ל-/login */}
        <button type="button" className="logout" onClick={logout} aria-label="יציאה" title="יציאה">
          <Icon name="logout" />
        </button>
      </div>
      {changingPassword && <ChangePasswordPopup onClose={() => setChangingPassword(false)} />}
    </nav>
  );
}
