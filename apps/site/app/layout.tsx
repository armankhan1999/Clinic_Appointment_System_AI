import type { Metadata, Viewport } from "next";
import { Stack_Sans_Headline, Stack_Sans_Text } from "next/font/google";

import "./globals.css";

// Same type system as the dashboard; next/font self-hosts both families, so the CSP stays font-src 'self'.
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
  title: "SlotSense AI | The AI front desk for hospitals and clinics",
  description:
    "SlotSense AI books, moves and cancels hospital appointments in chat at any hour, sends reminders, and gives the front desk one live view of the day.",
};

export const viewport: Viewport = {
  themeColor: "#f7f6fd",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en-IN" className={`${headline.variable} ${text.variable}`}>
      <body>{children}</body>
    </html>
  );
}
