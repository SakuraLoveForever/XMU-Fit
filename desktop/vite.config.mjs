import { defineConfig } from "vite";
import { resolve } from "node:path";

export default defineConfig(({ mode }) => {
  if (mode === "demo") {
    return {
      base: "./",
      build: {
        outDir: resolve(import.meta.dirname, "../docs"),
        emptyOutDir: false,
        assetsDir: "demo-assets",
        rollupOptions: {
          input: resolve(import.meta.dirname, "index.html"),
        },
      },
    };
  }
  return {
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
  };
});
