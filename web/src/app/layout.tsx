import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: "AI Job Radar",
  description: "AI engineering roles at startups, ranked against your profile.",
};

const NAV = [
  { href: "/", label: "Feed" },
  { href: "/market", label: "Market" },
  { href: "/profile", label: "Profile" },
] as const;

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body className="bg-white text-gray-900 antialiased">
        <header className="border-b border-gray-200">
          <nav className="mx-auto flex max-w-3xl items-center gap-6 px-4 py-3">
            <span className="font-semibold">AI Job Radar</span>
            {NAV.map((item) => (
              <Link key={item.href} href={item.href} className="text-sm hover:underline">
                {item.label}
              </Link>
            ))}
          </nav>
        </header>
        <main className="mx-auto max-w-3xl px-4 py-6">{children}</main>
      </body>
    </html>
  );
}
