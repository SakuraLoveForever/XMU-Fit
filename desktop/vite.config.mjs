import { defineConfig } from "vite";
import { resolve } from "node:path";

export default defineConfig(({ mode }) => ({
  build: {
    rollupOptions: {
      input:
        mode === "browser"
          ? resolve(import.meta.dirname, "index.html")
          : {
              main: resolve(import.meta.dirname, "index.html"),
              splash: resolve(import.meta.dirname, "splash.html"),
            },
    },
  },
}));
