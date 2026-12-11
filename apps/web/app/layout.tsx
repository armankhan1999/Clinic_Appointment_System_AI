import type { Metadata, Viewport } from "next";
import { Stack_Sans_Headline, Stack_Sans_Text } from "next/font/google";

import { Providers } from "@/components/providers";

import "./globals.css";

// SlotSense AI type system (.claude/skills/slotsense-design/references/tokens.md). next/font self-hosts
// both families at build time, so the browser never calls Google and the CSP stays font-src 'self'.
const headline = Stack_Sans_Headline({
  subsets: ["latin", "latin-ext"],
  weight: "variable",
  display: "swap",
  variable: "--font-headline",
  // next/font has no metric overrides for Stack Sans; fall back to the system UI font as is.
  adjustFontFallback: false,
  fallback: ["ui-sans-serif", "system-ui", "sans-serif"],
});

const text = Stack_Sans_Text({
  subsets: ["latin", "latin-ext"],
  weight: "variable",
  display: "swap",
  variable: "--font-text",
  adjustFontFallback: false,
  fallback: ["ui-sans-serif", "system-ui", "sans-serif"],
});

export const metadata: Metadata = {
  title: { template: "%s | SlotSense AI", default: "SlotSense AI" },
  description: "SlotSense AI front desk: today's appointments, walk-in booking and hospital administration.",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#0E1038",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${headline.variable} ${text.variable}`}>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
