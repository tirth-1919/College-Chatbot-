import { PHASE_DEVELOPMENT_SERVER } from "next/constants.js";

/** @type {import('next').NextConfig} */
const staticExport = process.env.NEXT_OUTPUT === "export";

function getPublicUrl(name, { originOnly = false } = {}) {
  const value = process.env[name]?.trim();
  let url;
  try {
    url = new URL(value || "");
  } catch {
    throw new Error(`${name} must be configured as a public HTTPS URL for static export.`);
  }

  const hostname = url.hostname.toLowerCase();
  if (
    url.protocol !== "https:" ||
    !hostname ||
    hostname === "localhost" ||
    hostname.endsWith(".localhost") ||
    hostname === "127.0.0.1" ||
    hostname === "[::1]" ||
    url.username ||
    url.password ||
    url.search ||
    url.hash ||
    (originOnly
      ? url.pathname !== "/"
      : !url.pathname.replace(/\/+$/, "").endsWith("/api/v1"))
  ) {
    throw new Error(
      `${name} must be a public HTTPS ${originOnly ? "origin" : "API URL ending in /api/v1"} for static export.`
    );
  }

  return originOnly ? url.origin : value.replace(/\/+$/, "");
}

const nextConfig = (phase) => ({
  reactStrictMode: true,
  output: staticExport ? "export" : "standalone",
  trailingSlash: staticExport,
  // Keep development artifacts separate so a production build cannot replace
  // manifests or static chunks while `next dev` is serving the admin portal.
  distDir: phase === PHASE_DEVELOPMENT_SERVER ? ".next-dev" : ".next",
  env: {
    NEXT_PUBLIC_API_URL: staticExport
      ? getPublicUrl("NEXT_PUBLIC_API_URL")
      : process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1",
    NEXT_PUBLIC_USER_URL: staticExport
      ? getPublicUrl("NEXT_PUBLIC_USER_URL", { originOnly: true })
      : process.env.NEXT_PUBLIC_USER_URL || "",
  },
});

export default nextConfig;

