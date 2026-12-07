import { defineConfig, type Plugin } from "vite";

/**
 * In the `public` mode (`vite build --mode public`), drops the real platform jobs that failed or were cancelled from the
 * sample data before it is bundled, so a published sample site does not carry them at all.
 */
function publicSample(on: boolean): Plugin {
  return {
    name: "public-sample",
    enforce: "pre",
    transform(code, id) {
      if (!on || !id.endsWith("/sample/jobs.json")) return null;
      const file = JSON.parse(code) as {
        jobs: { source: { kind: string }; detail: { state: string } }[];
      };
      file.jobs = file.jobs.filter(
        (job) =>
          job.source.kind !== "platform" || !["failed", "cancelled"].includes(job.detail.state),
      );
      return { code: JSON.stringify(file), map: null };
    },
  };
}

// In development, run the API on :8000 and `pnpm dev`; API calls are proxied.
export default defineConfig(({ mode }) => ({
  plugins: [publicSample(mode === "public")],
  server: { proxy: { "/v1": "http://127.0.0.1:8000" } },
  build: { outDir: "dist", sourcemap: true },
}));
