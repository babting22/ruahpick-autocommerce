/** @type {import('next').NextConfig} */
const isGhPages = process.env.GITHUB_PAGES === "true";
const repoBasePath = "/ruahpick-autocommerce";

const backendInternalUrl = (
  process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8000"
).replace(/\/$/, "");

const nextConfig = {
  reactStrictMode: true,
  ...(isGhPages
    ? {
        output: "export",
        basePath: repoBasePath,
        assetPrefix: `${repoBasePath}/`,
        trailingSlash: true,
        images: { unoptimized: true },
        env: {
          NEXT_PUBLIC_BASE_PATH: repoBasePath,
          NEXT_PUBLIC_STATIC_MODE: "true",
        },
      }
    : {
        env: {
          NEXT_PUBLIC_BASE_PATH: "",
          NEXT_PUBLIC_STATIC_MODE: "false",
        },
        async rewrites() {
          // Next.js App Router /api/auth/* routes take priority automatically;
          // all remaining /api/* requests proxy cleanly to the FastAPI backend.
          return [
            {
              source: "/api/:path*",
              destination: `${backendInternalUrl}/api/:path*`,
            },
          ];
        },
      }),
};

export default nextConfig;
