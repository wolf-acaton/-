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
  { to: "/", label: "מפת קומות", roles: ALL, group: "main" },
  { to: "/rooms/:id", label: "חדר", roles: ALL, inMenu: false },
  { to: "/alerts", label: "התראות", roles: ["caretaker", "secretary"], group: "main" },
  { to: "/savings", label: "דוח חיסכון", roles: ["caretaker", "management"], group: "reports" },
  { to: "/faults", label: "תקלות", roles: ALL, group: "maintenance" },
  // כולן צופות (השרת מסנן למזכירה את השנתון שלה), רק אב הבית עורך ומוסיף (#35)
  { to: "/ac", label: "כרטיסי מזגנים", roles: ALL, group: "maintenance" },
  { to: "/ac/:id", label: "כרטיס מזגן", roles: ALL, inMenu: false },
  // כולן צופות (השרת מסנן למזכירה את השנתון שלה), רק אב הבית לוחץ "נוקה" (#36)
  { to: "/cleaning", label: "לניקוי", roles: ALL, group: "maintenance" },
  { to: "/maintenance-report", label: "דוח תחזוקה", roles: ["caretaker", "management"], group: "reports" },
  { to: "/overview", label: "תצוגת מזכירה והנהלה", roles: ALL, group: "main" },
  { to: "/settings", label: "כללים והגדרות", roles: ALL, group: "admin" }, // כולן צופות, רק אב הבית עורכת (#14)
  { to: "/users", label: "משתמשים", roles: ["caretaker"], group: "admin" },
];

// הקבוצות בתפריט (#108), לפי הסדר. group בכל מסך אומר לאיזו קבוצה הוא שייך.
export const MENU_GROUPS = [
  { id: "main", label: null },
  { id: "maintenance", label: "תחזוקה" },
  { id: "reports", label: "דוחות" },
  { id: "admin", label: "ניהול" },
];

export function menuFor(role) {
  return screens.filter((s) => s.inMenu !== false && s.roles.includes(role));
}

// התפריט מחולק לקבוצות. קבוצה שאין בה אף מסך שהתפקיד רשאי לראות לא מוצגת.
export function menuGroupsFor(role) {
  const items = menuFor(role);
  return MENU_GROUPS.map((g) => ({ ...g, items: items.filter((s) => s.group === g.id) })).filter(
    (g) => g.items.length > 0,
  );
}

export function canOpen(pathname, role) {
  const screen = screens.find((s) => matchPath(s.to, pathname));
  return Boolean(screen) && screen.roles.includes(role);
}
