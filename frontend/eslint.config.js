// הגדרות ESLint (#131) – בדיקת איכות לקוד הלקוח. רץ ב-CI על כל PR.
// להרצה מקומית מתיקיית frontend:   npm run lint
import js from "@eslint/js";
import react from "eslint-plugin-react";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";

export default [
  { ignores: ["dist", "node_modules"] },
  js.configs.recommended,
  react.configs.flat.recommended,
  react.configs.flat["jsx-runtime"],
  {
    files: ["**/*.{js,jsx}"],
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "module",
      globals: globals.browser,
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    settings: { react: { version: "detect" } },
    plugins: { "react-hooks": reactHooks },
    rules: {
      // שני הכללים הקלאסיים של hooks. כללי ה-React Compiler החדשים (v7) דורשים שינוי התנהגות של מסכים, ולכן לא כאן.
      "react-hooks/rules-of-hooks": "error",
      "react-hooks/exhaustive-deps": "warn",
      "react/prop-types": "off", // הפרויקט לא משתמש ב-PropTypes
      "react/no-unescaped-entities": "off", // מרכאות בטקסט העברי ("כמו כאן") תקינות ב-JSX
      "no-unused-vars": ["error", { varsIgnorePattern: "^[A-Z_]", argsIgnorePattern: "^_" }],
    },
  },
  {
    // הבדיקות רצות ב-Vitest, עם הגלובליים של Node
    files: ["src/**/*.test.{js,jsx}", "src/test/**", "vite.config.js", "eslint.config.js"],
    languageOptions: { globals: { ...globals.node } },
  },
];
