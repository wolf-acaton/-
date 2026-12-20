// מה כל תפקיד רואה בתפריט ולאן מותר לו להיכנס (#131).
// ההרשאות האמיתיות נבדקות בשרת. הבדיקה כאן מוודאת שהתפריט לא מציג מסך שאסור לתפקיד.
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import Sidebar from "./components/Sidebar.jsx";
import { canOpen, menuFor, menuGroupsFor } from "./navigation.js";
import { AuthProvider, TOKEN_KEY, USER_KEY } from "./useAuth.jsx";
import { fakeServer, jsonResponse } from "./test/fakeServer.js";

// בדיוק המסכים בתפריט של כל תפקיד, לפי הסדר שבו הם מוצגים
const EXPECTED_MENU = {
  caretaker: [
    "מפת קומות",
    "התראות",
    "תצוגת מזכירה והנהלה",
    "תקלות",
    "כרטיסי מזגנים",
    "לניקוי",
    "דוח חיסכון",
    "דוח תחזוקה",
    "כללים והגדרות",
    "משתמשים",
  ],
  secretary: ["מפת קומות", "התראות", "תצוגת מזכירה והנהלה", "תקלות", "כרטיסי מזגנים", "לניקוי", "כללים והגדרות"],
  management: [
    "מפת קומות",
    "תצוגת מזכירה והנהלה",
    "תקלות",
    "כרטיסי מזגנים",
    "לניקוי",
    "דוח חיסכון",
    "דוח תחזוקה",
    "כללים והגדרות",
  ],
};

const USERS = {
  caretaker: { id: 1, name: "משה כהן", username: "caretaker", role: "caretaker", grade_id: null },
  secretary: { id: 2, name: "רחל לוי", username: "secretary_d", role: "secretary", grade_id: 4 },
  management: { id: 3, name: "שרה כץ", username: "management", role: "management", grade_id: null },
};

function menuLabels(role) {
  return menuGroupsFor(role).flatMap((g) => g.items.map((s) => s.label));
}

async function renderSidebarAs(role) {
  localStorage.setItem(TOKEN_KEY, `token-${role}`);
  localStorage.setItem(USER_KEY, JSON.stringify(USERS[role]));
  fakeServer({ "/api/me": () => jsonResponse(200, USERS[role]) });
  render(
    <MemoryRouter>
      <AuthProvider>
        <Sidebar />
      </AuthProvider>
    </MemoryRouter>,
  );
  return screen.findByRole("navigation", { name: "תפריט ראשי" });
}

describe.each(Object.keys(EXPECTED_MENU))("התפריט של %s", (role) => {
  it("כולל בדיוק את המסכים המותרים, לפי הסדר", () => {
    expect(menuLabels(role)).toEqual(EXPECTED_MENU[role]);
  });

  it("מוצג במסך עם הקישורים האלה בלבד", async () => {
    const nav = await renderSidebarAs(role);
    const links = within(nav).getAllByRole("link").map((a) => a.textContent.trim());
    expect(links).toEqual(EXPECTED_MENU[role]);
  });

  it("כל מסך בתפריט גם פתוח לתפקיד", () => {
    for (const screenItem of menuFor(role)) expect(canOpen(screenItem.to, role)).toBe(true);
  });
});

describe("הרשאות מסכים", () => {
  it("משתמשים – רק לאב הבית", () => {
    expect(canOpen("/users", "caretaker")).toBe(true);
    expect(canOpen("/users", "secretary")).toBe(false);
    expect(canOpen("/users", "management")).toBe(false);
  });

  it("התראות – לא להנהלה", () => {
    expect(canOpen("/alerts", "caretaker")).toBe(true);
    expect(canOpen("/alerts", "secretary")).toBe(true);
    expect(canOpen("/alerts", "management")).toBe(false);
  });

  it("דוחות – לא למזכירה", () => {
    expect(canOpen("/savings", "secretary")).toBe(false);
    expect(canOpen("/maintenance-report", "secretary")).toBe(false);
  });

  it("מסכים עם מספר בכתובת פתוחים לכולן ולא מופיעים בתפריט", () => {
    for (const role of Object.keys(EXPECTED_MENU)) {
      expect(canOpen("/rooms/101", role)).toBe(true);
      expect(canOpen("/ac/101-A", role)).toBe(true);
    }
    expect(menuLabels("caretaker")).not.toContain("חדר");
  });

  it("מסך שלא קיים חסום לכולן", () => {
    expect(canOpen("/no-such-screen", "caretaker")).toBe(false);
  });
});
