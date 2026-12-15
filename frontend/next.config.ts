import type { NextConfig } from "next";

const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:28000";
const dev = process.env.NODE_ENV !== "production";
const tiles = "https://tiles.openfreemap.org";

// Strict CSP: no third-party scripts, no frames, network limited to the API and the tiles.
// 'unsafe-inline' remains for Next.js bootstrap scripts and MapLibre styles.
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  `img-src 'self' data: blob: ${tiles}`,
  "font-src 'self' data:",
  `connect-src 'self' ${api} ${tiles}${dev ? " ws://127.0.0.1:3200 ws://localhost:3200 ws://192.168.1.40:3200" : ""}`,
  "worker-src 'self' blob:",
  "child-src 'self' blob:",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  devIndicators: false,
  allowedDevOrigins: ["127.0.0.1", "localhost", "192.168.1.40"],
  turbopack: {
    rules: {
      "*.css": { loaders: ["@tailwindcss/turbopack"], as: "*.css" },
    },
  },
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          { key: "Content-Security-Policy", value: csp },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};

export default nextConfig;
