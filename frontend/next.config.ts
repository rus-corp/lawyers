import type { NextConfig } from "next";

// Moved pages are redirected by src/proxy.ts from the list kept in the admin panel.
const nextConfig: NextConfig = {
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
