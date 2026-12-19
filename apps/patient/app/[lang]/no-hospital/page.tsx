import type { Metadata } from "next";

import { UnavailablePage, UnknownSitePage } from "@/components/no-hospital";
import { pageContext } from "@/lib/page-context";

export async function generateMetadata(): Promise<Metadata> {
  const { site, messages } = await pageContext();
  const { title } = site.state === "unavailable" ? messages.patient.unavailable : messages.patient.unknownSite;
  return { title: { absolute: `${title} | SlotSense AI` }, robots: { index: false } };
}

/** What proxy.ts shows, at every address, while there is no hospital to show. */
export default async function NoHospitalPage() {
  const { site, ...language } = await pageContext();
  return site.state === "unavailable" ? <UnavailablePage {...language} {...site} /> : <UnknownSitePage {...language} />;
}
