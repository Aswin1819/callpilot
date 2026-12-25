import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Every page fetches data from the CallPilot API in the browser, so the
  // server only renders static shells. Cache Components (the Next 16 default
  // scaffold) is kept on; dynamic URL bits are read inside <Suspense>.
  cacheComponents: true,
  partialPrefetching: true,
  // Produces .next/standalone with a minimal server.js, used by the Dockerfile.
  output: "standalone",
  // No floating dev badge: it covers the call controls on small screens and shows up in screenshots.
  devIndicators: false,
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
