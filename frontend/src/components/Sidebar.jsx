import { NavLink } from "react-router-dom";
import { navLinks } from "../navigation.js";

export default function Sidebar() {
  return (
    <nav className="sidebar">
      <h2>אקלימה</h2>
      {navLinks.map(({ to, label }) => (
        <NavLink key={to} to={to} end={to === "/"}>
          {label}
        </NavLink>
      ))}
      <hr />
      <NavLink to="/login">יציאה</NavLink>
    </nav>
  );
}
