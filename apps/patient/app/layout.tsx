import type { Metadata } from "next";
import { headers } from "next/headers";

import { decodeSite, SITE_HEADER } from "@/lib/site";

import "./globals.css";

export async function generateMetadata(): Promise<Metadata> {
  const site = decodeSite((await headers()).get(SITE_HEADER));
  return site.state === "open" ? { title: site.tenant.name } : { title: "SlotSense AI", robots: { index: false } };
}

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const site = decodeSite((await headers()).get(SITE_HEADER));
  return (
    <html lang="en">
      <body>
        {site.state === "open" && children}
        {site.state === "unknown" && <h1>We couldn&apos;t find a hospital at this address</h1>}
        {site.state === "unavailable" && <h1>This page isn&apos;t available right now</h1>}
      </body>
    </html>
  );
}
