import { defineConfig } from "vitest/config";
import { resolve } from "path";

export default defineConfig({
  test: {
    environment: "jsdom",
    globals: true,
  },
  resolve: {
    alias: {
      "@/lib/auth-session": resolve(__dirname, "../user-frontend/src/lib/auth-session.ts"),
      "@": resolve(__dirname, "./src"),
    },
  },
});
