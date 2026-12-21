// הכנה לכל בדיקות המסכים (#131): התאמות כמו toBeInTheDocument, וניקוי בין בדיקה לבדיקה.
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});
