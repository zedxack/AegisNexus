import react from "@vitejs/plugin-react";
import { readFileSync } from "node:fs";
import { defineConfig } from "vitest/config";

// `make frontend-dev`: the dev server proxies /api (incl. the SSE stream) to the real backend,
// so the browser sees ONE origin exactly like production (cookies, SameSite=Strict, CSRF Origin).
const backend = process.env.AEGIS_BACKEND ?? "http://127.0.0.1:8000";

const { version } = JSON.parse(readFileSync(new URL("./package.json", import.meta.url), "utf8")) as { version: string };

export default defineConfig({
  plugins: [react()],
  define: { __APP_VERSION__: JSON.stringify(version) },
  server: { port: 5173, strictPort: true, proxy: { "/api": { target: backend, changeOrigin: false } } },
  build: { outDir: "dist", sourcemap: false, target: "es2022", assetsInlineLimit: 0 },
  test: { include: ["src/**/*.test.{ts,tsx}"], environment: "node" },
});
