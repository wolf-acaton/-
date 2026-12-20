import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: { port: 5173 },
  // בדיקות המסכים (#131): npm test
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.js"],
  },
});
