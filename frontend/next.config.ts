import type { NextConfig } from "next";

// The browser only talks to /api/* on this app; Next proxies it to the backend.
// BACKEND_URL is read at build time: localhost for `pnpm dev`, http://backend:8080 in the Docker image.
const backend = process.env.BACKEND_URL ?? "http://localhost:8080";

const config: NextConfig = {
  output: "standalone", // small self-contained server for the Docker image
  compress: false, // gzip would buffer the /api/stream SSE
  poweredByHeader: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
  async headers() {
    return [{
      source: "/:path*",
      headers: [
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "X-Frame-Options", value: "DENY" },
        { key: "Referrer-Policy", value: "same-origin" },
      ],
    }];
  },
};

export default config;
