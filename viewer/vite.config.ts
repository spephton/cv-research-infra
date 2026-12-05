import { defineConfig } from "vite";

// In development, run the API on :8000 and `pnpm dev`; API calls are proxied.
export default defineConfig({
  server: { proxy: { "/v1": "http://127.0.0.1:8000" } },
  build: { outDir: "dist", sourcemap: true },
});
