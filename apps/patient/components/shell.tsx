import type { Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { BrandMark } from "@slotsense/ui/brand-mark";
import Link from "next/link";

import { LanguageSwitch } from "@/components/language-switch";
import { PhoneNumber } from "@/components/phone-number";
import type { Tenant } from "@/lib/site";
import { languageOf } from "@/lib/text";

const MAIN_ID = "main";

interface ShellProps {
  locale: Locale;
  messages: Messages;
  /** Left side of the header. The home page shows the hospital's name as its heading instead. */
  title?: React.ReactNode;
  footer?: React.ReactNode;
  children: React.ReactNode;
}

/** Skip link, header, main area and footer of every page. */
export function Shell({ locale, messages, title, footer, children }: ShellProps) {
  const { shell } = messages.patient;
  return (
    <>
      <a
        href={`#${MAIN_ID}`}
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-10 focus:rounded-md focus:bg-card focus:px-4 focus:py-3 focus:font-medium"
      >
        {shell.skip}
      </a>
      <header className="bg-navy-deep text-white [&_:focus-visible]:outline-sidebar-ring">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-5 py-2 md:px-8">
          <div className="min-w-0">{title}</div>
          <LanguageSwitch locale={locale} label={shell.language} />
        </div>
      </header>
      <main id={MAIN_ID} tabIndex={-1} className="flex-1 outline-none">
        {children}
      </main>
      <footer className="border-t bg-card">
        <div className="mx-auto flex max-w-5xl flex-col gap-4 px-5 py-6 md:flex-row md:items-center md:justify-between md:px-8">
          {footer}
          <p className="flex items-center gap-2 text-body-sm text-muted-foreground">
            <BrandMark className="size-6 rounded-sm shadow-none [&_svg]:size-3.5" />
            {shell.poweredBy}
          </p>
        </div>
      </footer>
    </>
  );
}

/** The shell of a hospital's pages: its phone number is in the same place on all of them (WCAG 3.2.6). */
export function HospitalShell({ tenant, home = false, ...props }: { tenant: Tenant; home?: boolean } & Omit<ShellProps, "title" | "footer">) {
  const { locale, messages } = props;
  return (
    <Shell
      {...props}
      title={
        !home && (
          <Link
            href={`/${locale}`}
            lang={languageOf(tenant.name)}
            className="flex min-h-11 items-center font-heading text-title font-medium wrap-anywhere"
          >
            {tenant.name}
          </Link>
        )
      }
      footer={
        tenant.phone !== "" && (
          <p className="flex flex-wrap items-center gap-x-2 text-body-sm">
            {messages.patient.shell.help}
            <PhoneNumber phone={tenant.phone} />
          </p>
        )
      }
    />
  );
}
