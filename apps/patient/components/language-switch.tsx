"use client";

import { LOCALE_NAMES, LOCALES, localePath, splitLocale, type Locale } from "@slotsense/i18n/locales";
import { usePathname } from "next/navigation";

/**
 * Links to this page in each language. Plain links, not client navigation: the whole document changes its language and
 * its fonts, the proxy remembers the choice, and they work before and without JavaScript.
 */
export function LanguageSwitch({ locale, label }: { locale: Locale; label: string }) {
  const { path } = splitLocale(usePathname());
  return (
    <nav aria-label={label} className="ml-auto flex shrink-0 gap-1">
      {LOCALES.map((each) => (
        <a
          key={each}
          href={localePath(each, path)}
          lang={each}
          hrefLang={each}
          aria-current={each === locale ? "true" : undefined}
          className="flex min-h-11 min-w-11 items-center justify-center rounded-md px-3 text-body-sm text-sidebar-foreground transition-colors hover:text-white aria-[current]:bg-sidebar-accent aria-[current]:font-medium aria-[current]:text-white"
        >
          {LOCALE_NAMES[each]}
        </a>
      ))}
    </nav>
  );
}
