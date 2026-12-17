import { headers } from "next/headers";

import { decodeSite, SITE_HEADER } from "@/lib/site";

export default async function HomePage() {
  const site = decodeSite((await headers()).get(SITE_HEADER));
  if (site.state !== "open") return null;
  return <h1>{site.tenant.name}</h1>;
}
