import { expect, test as base } from "@playwright/test";

import { HOST } from "./stack";

interface Seen {
  /** What the browser complained about: console errors and warnings, script errors, blocked content. */
  problems: string[];
  /** Every URL the page asked for. */
  requested: string[];
}

/**
 * Fails every test whose page logs a problem, breaks the Content-Security-Policy or asks another origin for anything
 * (P8-S01-AC1, AC2). The violation listener is needed because Chromium sends no reports from plain-HTTP pages.
 */
export const test = base.extend<{ cleanBrowser: Seen }>({
  cleanBrowser: [
    async ({ page }, use) => {
      const seen: Seen = { problems: [], requested: [] };
      page.on("console", (message) => {
        // A 404 or 503 page is a result some tests ask for; the browser reports its status as an error.
        const ownStatus = message.text().startsWith("Failed to load resource") && message.location().url === page.url();
        if (["error", "warning"].includes(message.type()) && !ownStatus) seen.problems.push(message.text());
      });
      page.on("pageerror", (error) => seen.problems.push(String(error)));
      page.on("request", (request) => seen.requested.push(request.url()));
      await page.exposeFunction("reportViolation", (violation: string) => seen.problems.push(violation));
      await page.addInitScript(() => {
        document.addEventListener("securitypolicyviolation", (event) => {
          const report = (window as unknown as { reportViolation(violation: string): void }).reportViolation;
          report(`CSP ${event.effectiveDirective} blocked ${event.blockedURI}`);
        });
      });

      await use(seen);

      expect(seen.problems).toEqual([]);
      const hosts = new Set(seen.requested.filter((url) => url.startsWith("http")).map((url) => new URL(url).hostname));
      expect([...hosts].filter((host) => host !== HOST && !host.endsWith(".localhost"))).toEqual([]);
      expect(hosts.size).toBeLessThanOrEqual(1);
    },
    { auto: true },
  ],
});

export { expect } from "@playwright/test";
