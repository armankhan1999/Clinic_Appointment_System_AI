import { toLocale, type Locale } from "@slotsense/i18n/locales";
import { messagesFor, type Messages } from "@slotsense/i18n/messages";
import { headers } from "next/headers";
import { lang } from "next/root-params";

import { decodeSite, SITE_HEADER, type Site, type Tenant } from "@/lib/site";

interface PageContext {
  site: Site;
  locale: Locale;
  messages: Messages;
}

/** Whose page this is, and in which language: both decided in proxy.ts. For server components. */
export async function pageContext(): Promise<PageContext> {
  const locale = toLocale(await lang());
  if (locale === null) throw new Error("a page was rendered without a language: proxy.ts did not run");
  return { site: decodeSite((await headers()).get(SITE_HEADER)), locale, messages: messagesFor(locale) };
}

/** For a hospital's own pages: proxy.ts shows every host without a hospital another page. */
export async function hospitalContext(): Promise<{ tenant: Tenant; locale: Locale; messages: Messages }> {
  const { site, ...language } = await pageContext();
  if (site.state !== "open") throw new Error(`a hospital page was rendered while the site is ${site.state}`);
  return { tenant: site.tenant, ...language };
}
