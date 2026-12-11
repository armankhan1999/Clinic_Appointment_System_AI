import { z } from "zod";

/*
 * Public configuration of the product site. NEXT_PUBLIC_* values are inlined at build time, so they are
 * validated when next.config.ts loads: a bad value fails `next build` instead of shipping a broken link.
 */
const httpUrl = z
  .url({ protocol: /^https?$/, message: "must be an http(s) URL" })
  .transform((value) => value.replace(/\/+$/, ""));

const schema = z.object({
  NEXT_PUBLIC_APP_URL: httpUrl,
  NEXT_PUBLIC_CONTACT_EMAIL: z.email({ message: "must be an email address" }),
});

export type SiteEnv = { appUrl: string; contactEmail: string };

export function parseSiteEnv(source: Record<string, string | undefined>): SiteEnv {
  const result = schema.safeParse({
    NEXT_PUBLIC_APP_URL: source.NEXT_PUBLIC_APP_URL,
    NEXT_PUBLIC_CONTACT_EMAIL: source.NEXT_PUBLIC_CONTACT_EMAIL,
  });
  if (!result.success) {
    const problems = result.error.issues.map((issue) => `${issue.path.join(".")} ${issue.message}`).join("; ");
    throw new Error(`Invalid site configuration (see apps/site/.env.example): ${problems}`);
  }
  return { appUrl: result.data.NEXT_PUBLIC_APP_URL, contactEmail: result.data.NEXT_PUBLIC_CONTACT_EMAIL };
}

export function siteEnv(): SiteEnv {
  // Written out in full so Next.js can inline the values into client bundles too.
  return parseSiteEnv({
    NEXT_PUBLIC_APP_URL: process.env.NEXT_PUBLIC_APP_URL,
    NEXT_PUBLIC_CONTACT_EMAIL: process.env.NEXT_PUBLIC_CONTACT_EMAIL,
  });
}
