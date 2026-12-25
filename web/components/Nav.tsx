"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { ThemeToggle } from "./ThemeToggle";

const LINKS = [
  { href: "/", label: "Dashboard", match: (p: string) => p === "/" || p.startsWith("/campaigns") },
  { href: "/calls", label: "Calls", match: (p: string) => p.startsWith("/calls") || p.startsWith("/call/") },
  { href: "/compliance", label: "Compliance", match: (p: string) => p.startsWith("/compliance") },
];

/** Product mark: a handset inside a speech bubble, in the accent colour. */
export function LogoMark({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden>
      <rect width="32" height="32" rx="8" className="fill-primary" />
      <path
        d="M11.6 8.5c.5 0 .9.3 1.1.7l1.3 3c.2.5.1 1-.3 1.4l-1.4 1.2a10 10 0 0 0 4.9 4.9l1.2-1.4c.4-.4.9-.5 1.4-.3l3 1.3c.4.2.7.6.7 1.1v2.4c0 .7-.5 1.2-1.2 1.2A14.3 14.3 0 0 1 8.5 9.7c0-.7.5-1.2 1.2-1.2h1.9Z"
        className="fill-primary-foreground"
      />
    </svg>
  );
}

export function Nav() {
  const pathname = usePathname() ?? "/";
  const [open, setOpen] = useState(false);
  const links = (
    <ul className="flex flex-col gap-1 sm:flex-row">
      {LINKS.map((l) => {
        const active = l.match(pathname);
        return (
          <li key={l.href}>
            <Link
              href={l.href}
              onClick={() => setOpen(false)}
              aria-current={active ? "page" : undefined}
              className={`flex min-h-control items-center rounded-md px-3 text-sm font-medium transition-colors duration-150 ${
                active
                  ? "bg-primary-soft text-primary-soft-foreground"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground"
              }`}
            >
              {l.label}
            </Link>
          </li>
        );
      })}
    </ul>
  );
  return (
    <header className="sticky top-0 z-40 border-b border-border bg-card/90 backdrop-blur">
      <nav aria-label="Main" className="mx-auto flex h-16 max-w-7xl items-center gap-6 px-4 sm:px-6">
        <Link href="/" className="flex items-center gap-2 text-lg font-semibold tracking-tight text-foreground">
          <LogoMark />
          CallPilot
          <span className="hidden rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground md:inline">
            Test calls only
          </span>
        </Link>
        <div className="hidden sm:block">{links}</div>
        <div className="ml-auto flex items-center gap-1">
          <ThemeToggle />
          <button
            type="button"
            className="inline-flex size-control items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground sm:hidden"
            aria-expanded={open}
            aria-controls="mobile-nav"
            aria-label={open ? "Close menu" : "Open menu"}
            onClick={() => setOpen((o) => !o)}
          >
            <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
              {open ? <path d="M6 6l12 12M18 6L6 18" /> : <path d="M4 7h16M4 12h16M4 17h16" />}
            </svg>
          </button>
        </div>
      </nav>
      {open && (
        <div id="mobile-nav" className="border-t border-border px-4 py-2 sm:hidden">
          {links}
        </div>
      )}
    </header>
  );
}
