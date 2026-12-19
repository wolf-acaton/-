import { matchPath } from "react-router-dom";

export const ROLE_LABELS = {
  caretaker: "אב הבית",
  secretary: "מזכירת שנתון",
  management: "הנהלה",
};

const ALL = Object.keys(ROLE_LABELS);

// כל המסכים, ומי רשאית להיכנס לכל אחד (roles).
// inMenu: false – מסך שצריך מספר בכתובת, ולכן לא מופיע בתפריט.
// מסך חדש ב-App.jsx חייב להופיע גם כאן, אחרת הוא חסום לכולן.
// ההרשאות האמיתיות נבדקות בשרת. כאן זו רק נוחות.
const screens = [
  { to: "/", label: "מפת קומות", roles: ALL },
  { to: "/rooms/:id", label: "חדר", roles: ALL, inMenu: false },
  { to: "/alerts", label: "התראות", roles: ["caretaker", "secretary"] },
  { to: "/savings", label: "דוח חיסכון", roles: ["caretaker", "management"] },
  { to: "/faults", label: "תקלות", roles: ALL },
  // כולן צופות (השרת מסנן למזכירה את השנתון שלה), רק אב הבית עורך ומוסיף (#35)
  { to: "/ac", label: "כרטיסי מזגנים", roles: ALL },
  { to: "/ac/:id", label: "כרטיס מזגן", roles: ALL, inMenu: false },
  // כולן צופות (השרת מסנן למזכירה את השנתון שלה), רק אב הבית לוחץ "נוקה" (#36)
  { to: "/cleaning", label: "לניקוי", roles: ALL },
  { to: "/maintenance-report", label: "דוח תחזוקה", roles: ["caretaker", "management"] },
  { to: "/overview", label: "תצוגת מזכירה והנהלה", roles: ALL },
  { to: "/settings", label: "כללים והגדרות", roles: ALL }, // כולן צופות, רק אב הבית עורכת (#14)
  { to: "/users", label: "משתמשים", roles: ["caretaker"] },
];

export function menuFor(role) {
  return screens.filter((s) => s.inMenu !== false && s.roles.includes(role));
}

export function canOpen(pathname, role) {
  const screen = screens.find((s) => matchPath(s.to, pathname));
  return Boolean(screen) && screen.roles.includes(role);
}
