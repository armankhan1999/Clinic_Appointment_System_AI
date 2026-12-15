import type { Metadata, Viewport } from "next";
import { Stack_Sans_Headline, Stack_Sans_Text } from "next/font/google";
import { connection } from "next/server";

import { Providers } from "@/components/providers";

import "./globals.css";

// The same type system as the staff dashboard. next/font needs these calls in each app; it self-hosts both families.
const headline = Stack_Sans_Headline({
  subsets: ["latin", "latin-ext"],
  weight: "variable",
  display: "swap",
  variable: "--font-headline",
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
  title: { template: "%s | SlotSense AI", default: "Operations console | SlotSense AI" },
  description: "SlotSense AI operations console, for SlotSense AI operators only.",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#0E1038",
};

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // Every page renders per request: a prerendered page could not carry the request's nonce.
  await connection();

  return (
    <html lang="en" className={`${headline.variable} ${text.variable}`}>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
