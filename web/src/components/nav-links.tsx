"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const NAV = [
  { href: "/", label: "Feed" },
  { href: "/market", label: "Market" },
  { href: "/profile", label: "Profile" },
] as const;

export function NavLinks() {
  const pathname = usePathname();
  return (
    <ul className="flex gap-1 text-sm">
      {NAV.map((item) => {
        const current =
          item.href === "/"
            ? pathname === "/" || pathname.startsWith("/postings")
            : pathname.startsWith(item.href);
        return (
          <li key={item.href}>
            <Link
              href={item.href}
              aria-current={current ? "page" : undefined}
              className={`inline-block rounded-control px-3 py-2 ${
                current
                  ? "bg-accent-soft font-medium text-accent-strong"
                  : "text-muted hover:text-ink"
              }`}
            >
              {item.label}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
