// מסך ההתחברות (#15, נבדק ב-#131): נטען, שגיאת כניסה מוצגת בבירור, וכניסה תקינה מעבירה למפת הקומות.
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { AuthProvider, TOKEN_KEY } from "../useAuth.jsx";
import { fakeServer, jsonResponse, serverDown } from "../test/fakeServer.js";
import LoginPage from "./LoginPage.jsx";

function renderLogin() {
  render(
    <MemoryRouter initialEntries={["/login"]}>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/" element={<h1>מפת קומות</h1>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

async function fillAndSubmit(username = "caretaker", password = "1234") {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("שם משתמש"), username);
  await user.type(screen.getByLabelText("סיסמה"), password);
  await user.click(screen.getByRole("button", { name: "כניסה" }));
}

describe("מסך ההתחברות", () => {
  it("נטען עם שדות שם משתמש וסיסמה וכפתור כניסה", () => {
    renderLogin();
    expect(screen.getByRole("heading", { name: "קונטרול אייר" })).toBeInTheDocument();
    expect(screen.getByLabelText("שם משתמש")).toBeInTheDocument();
    expect(screen.getByLabelText("סיסמה")).toHaveAttribute("type", "password");
    expect(screen.getByRole("button", { name: "כניסה" })).toBeEnabled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("סיסמה שגויה מציגה הודעה ברורה ונשארים במסך", async () => {
    fakeServer({ "/api/login": () => jsonResponse(401, { detail: "Invalid credentials" }) });
    renderLogin();
    await fillAndSubmit("caretaker", "wrong");
    expect(await screen.findByRole("alert")).toHaveTextContent("שם משתמש או סיסמה שגויים");
    expect(screen.getByRole("button", { name: "כניסה" })).toBeInTheDocument();
    expect(localStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it("כשהשרת לא זמין מוצגת הודעה שונה", async () => {
    serverDown();
    renderLogin();
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent("השרת לא זמין");
  });

  it("כניסה תקינה שומרת את ההתחברות ומעבירה למפת הקומות", async () => {
    const fetchMock = fakeServer({
      "/api/login": () =>
        jsonResponse(200, {
          token: "t-1",
          user: { id: 1, name: "משה", username: "caretaker", role: "caretaker", grade_id: null },
        }),
    });
    renderLogin();
    await fillAndSubmit("  caretaker  ", "1234");
    expect(await screen.findByRole("heading", { name: "מפת קומות" })).toBeInTheDocument();
    expect(localStorage.getItem(TOKEN_KEY)).toBe("t-1");
    // שם המשתמש נשלח בלי רווחים מסביב
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ username: "caretaker", password: "1234" });
  });
});
