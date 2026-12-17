import { Link, Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../useAuth.jsx";
import { canOpen } from "../navigation.js";

// מי שלא מחוברת עוברת למסך ההתחברות
export function RequireAuth() {
  const { loggedIn } = useAuth();
  return loggedIn ? <Outlet /> : <Navigate to="/login" replace />;
}

// מי שמחוברת אבל המסך לא מותר לתפקיד שלה מקבלת הודעה
export function RequireRole() {
  const { user } = useAuth();
  const { pathname } = useLocation();
  if (canOpen(pathname, user.role)) return <Outlet />;
  return (
    <div>
      <h1>אין לך הרשאה למסך הזה</h1>
      <Link to="/">חזרה למפת הקומות</Link>
    </div>
  );
}
