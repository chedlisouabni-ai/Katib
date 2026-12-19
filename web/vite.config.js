import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  base: "/",
  build: {
    outDir: "../src/katib/webui",
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    port: 5173,
    // the interface texts live in ../src/katib/locales (shared with the server and the CLI)
    fs: { allow: [".."] },
    proxy: {
      "/api": "http://127.0.0.1:7860",
      "/media": "http://127.0.0.1:7860",
    },
  },
  jsx: {
    runtime: "automatic",
  },
});
