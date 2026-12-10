import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Every route is a server component that fetches from the FastAPI backend at request
  // time (D-041), so there is nothing for image optimization or static export to do yet.
  reactStrictMode: true,
  poweredByHeader: false,
};

export default nextConfig;
