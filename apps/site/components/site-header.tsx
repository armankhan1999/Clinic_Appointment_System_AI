"use client";

import { useSyncExternalStore } from "react";

import { BrandMark, BrandWordmark } from "@/components/brand";
import type { SiteEnv } from "@/lib/env";

const LINKS = [
  { href: "#booking", label: "How it works" },
  { href: "#reminders", label: "Reminders" },
  { href: "#desk", label: "Dashboard" },
  { href: "#platform", label: "Plans" },
] as const;

const TOP_THRESHOLD_PX = 24;

function subscribe(onChange: () => void) {
  window.addEventListener("scroll", onChange, { passive: true });
  return () => window.removeEventListener("scroll", onChange);
}

const atTopSnapshot = () => window.scrollY < TOP_THRESHOLD_PX;
// Server HTML (and no-JS visitors) get the solid header, which stays readable over every chapter.
const serverSnapshot = () => false;

export function SiteHeader({ env }: { env: SiteEnv }) {
  const atTop = useSyncExternalStore(subscribe, atTopSnapshot, serverSnapshot);
  return (
    <header
      data-at-top={atTop}
      className="fixed inset-x-0 top-0 z-50 h-[var(--header-height)] border-b border-navy/[0.07] bg-white/90 backdrop-blur-xl transition-[background-color,border-color] duration-300 data-[at-top=true]:border-transparent data-[at-top=true]:bg-transparent data-[at-top=true]:backdrop-blur-none"
    >
      <div className="mx-auto flex h-full max-w-[84rem] items-center justify-between gap-6 px-5 sm:px-8">
        <a href="#dawn" aria-label="SlotSense AI, back to the top" className="flex items-center gap-3 rounded-md">
          <BrandMark />
          <BrandWordmark />
        </a>
        <nav aria-label="Main" className="hidden lg:block">
          <ul className="flex items-center gap-1 text-[0.9375rem]">
            {LINKS.map((link) => (
              <li key={link.href}>
                <a href={link.href} className="rounded-md px-3 py-2 text-slate transition-colors duration-150 hover:text-navy">
                  {link.label}
                </a>
              </li>
            ))}
          </ul>
        </nav>
        <div className="flex items-center gap-2">
          <a
            href={`${env.appUrl}/login`}
            className="hidden h-10 items-center rounded-md px-4 text-[0.9375rem] font-medium transition-colors duration-150 hover:bg-navy/[0.05] sm:inline-flex"
          >
            Sign in
          </a>
          <a
            href={`mailto:${env.contactEmail}?subject=${encodeURIComponent("SlotSense AI demo")}`}
            className="inline-flex h-10 items-center rounded-md bg-navy px-4 text-[0.875rem] font-medium text-white transition-colors duration-150 hover:bg-navy-800 sm:text-[0.9375rem]"
          >
            Book a demo
          </a>
        </div>
      </div>
    </header>
  );
}
