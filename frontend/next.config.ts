import type { NextConfig } from "next";

const backend = process.env.VOICE_BACKEND_URL ?? "http://127.0.0.1:8765";
const dev = process.env.NODE_ENV === "development";

// Production is a static export served by the Python backend, so one process
// serves everything. In development, API calls are proxied to that backend.
const nextConfig: NextConfig = {
  ...(dev
    ? { rewrites: async () => [{ source: "/api/:path*", destination: `${backend}/api/:path*` }] }
    : { output: "export" as const }),
  reactCompiler: true,
  images: { unoptimized: true },
  turbopack: {
    root: __dirname,
    rules: { "*.css": { loaders: ["@tailwindcss/turbopack"], as: "*.css" } },
  },
};

export default nextConfig;
