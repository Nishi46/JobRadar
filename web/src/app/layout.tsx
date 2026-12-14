import type { Metadata } from "next";
import type { ReactNode } from "react";

import { AuthNav } from "@/components/auth-nav";
import { NavLinks } from "@/components/nav-links";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "AI Job Radar", template: "%s · AI Job Radar" },
  description: "AI engineering roles at startups, ranked against your profile.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-paper font-sans text-ink antialiased">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-10 focus:rounded-control focus:bg-surface focus:px-3 focus:py-2"
        >
          Skip to content
        </a>
        <header className="border-b border-line bg-surface">
          <nav
            aria-label="Main"
            className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-x-6 gap-y-1 px-4 py-2"
          >
            <span className="font-display text-lg">
              AI Job <span className="text-accent">Radar</span>
            </span>
            <div className="flex items-center gap-2">
              <NavLinks />
              <AuthNav />
            </div>
          </nav>
        </header>
        <main id="main" tabIndex={-1} className="mx-auto max-w-5xl px-4 py-6 sm:py-10">
          {children}
        </main>
      </body>
    </html>
  );
}
