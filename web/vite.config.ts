import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` serves the app locally and sends /api and /tiles to the live portal.
// Put PANOPTICON_COOKIE=<value of the panopticon_session cookie> in .env.local (untracked).
// The API refuses non-GET requests whose Origin is not the portal, so the dev server can read but not write.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "PANOPTICON_");
  const target = env.PANOPTICON_URL || "http://localhost:8081";
  const live = {
    target,
    changeOrigin: true,
    secure: true,
    headers: env.PANOPTICON_COOKIE ? { cookie: `panopticon_session=${env.PANOPTICON_COOKIE}` } : undefined,
  };
  return {
    plugins: [react()],
    build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 2000 },
    server: { port: 5173, strictPort: true, proxy: { "/api": live, "/tiles": live } },
  };
});
