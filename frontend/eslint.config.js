import js from "@eslint/js";
import jsxA11y from "eslint-plugin-jsx-a11y";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "node_modules", "playwright-report", "test-results"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  jsxA11y.flatConfigs.recommended,
  reactHooks.configs.flat.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: { globals: { ...globals.browser } },
    rules: {
      "@typescript-eslint/no-explicit-any": "error",
      // `role` is also the user role passed to our own components (not an ARIA attribute there)
      "jsx-a11y/aria-role": ["error", { ignoreNonDOM: true }],
      // scrollable regions must be focusable (axe: scrollable-region-focusable); they get role="region" + a label
      "jsx-a11y/no-noninteractive-tabindex": ["error", { roles: ["tabpanel", "region"] }],
    },
  },
  { files: ["public/*-worklet.js"], languageOptions: { globals: { ...globals.audioWorklet } } },
  { files: ["*.config.{js,ts}"], languageOptions: { globals: { ...globals.node } } },
);
