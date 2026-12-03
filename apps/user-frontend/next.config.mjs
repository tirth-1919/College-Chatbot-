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

const apiUrl = staticExport
  ? getPublicUrl("NEXT_PUBLIC_API_URL")
  : process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";
const adminUrl = staticExport
  ? getPublicUrl("NEXT_PUBLIC_ADMIN_URL", { originOnly: true })
  : process.env.NEXT_PUBLIC_ADMIN_URL || "";

const nextConfig = {
  reactStrictMode: true,
  output: staticExport ? "export" : "standalone",
  trailingSlash: staticExport,
  env: {
    NEXT_PUBLIC_API_URL: apiUrl,
    NEXT_PUBLIC_ADMIN_URL: adminUrl,
  },
};

export default nextConfig;

