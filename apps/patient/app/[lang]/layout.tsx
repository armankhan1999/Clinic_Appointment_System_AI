import type { Metadata, Viewport } from "next";
import { Noto_Sans_Devanagari, Stack_Sans_Headline, Stack_Sans_Text } from "next/font/google";

import { CrashTextProvider } from "@/components/crash";
import { pageContext } from "@/lib/page-context";

import "../globals.css";

/*
 * next/font copies the families into the build, so the browser only asks our own origin. The fallbacks are in
 * globals.css. Stack Sans has no metric overrides in next/font.
 */
const headline = Stack_Sans_Headline({
  subsets: ["latin"],
  weight: "variable",
  variable: "--font-headline",
  adjustFontFallback: false,
});
const text = Stack_Sans_Text({
  subsets: ["latin"],
  weight: "variable",
  variable: "--font-text",
  adjustFontFallback: false,
});
// Stack Sans has no Devanagari letters. Only the browser of someone who reads a Hindi page loads this one, and in one
// weight: 50 KB instead of 120 KB for all of them, which keeps the page within the budget of LLD 12.16.
const devanagari = Noto_Sans_Devanagari({
  subsets: ["devanagari"],
  weight: "400",
  variable: "--font-devanagari",
  adjustFontFallback: false,
  preload: false,
});

export async function generateMetadata(): Promise<Metadata> {
  const { site } = await pageContext();
  return site.state === "open" ? { title: { default: site.tenant.name, template: `%s | ${site.tenant.name}` } } : {};
}

export const viewport: Viewport = { themeColor: "#0E1038" };

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const { locale, messages } = await pageContext();
  const fonts = [headline.variable, text.variable, ...(locale === "hi" ? [devanagari.variable] : [])];
  return (
    <html lang={locale} className={fonts.join(" ")}>
      <body className="flex min-h-dvh flex-col wrap-anywhere">
        <CrashTextProvider value={messages.patient.crash}>{children}</CrashTextProvider>
      </body>
    </html>
  );
}
