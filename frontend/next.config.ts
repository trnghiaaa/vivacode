import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";

const withNextIntl = createNextIntlPlugin("./src/lib/i18n/request.ts");

const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  // The app root is this folder, whatever lockfiles exist further up.
  turbopack: { root: import.meta.dirname },

  // Every /api call goes to the backend on the same site, so the browser sends
  // the session cookie itself (engineering guide 4.3).
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backendUrl}/api/:path*` }];
  },
};

export default withNextIntl(nextConfig);
