import { expect, test } from "./browser";

// LLD 12.16: HTML, CSS and fonts of the first page, as sent over the network.
const LIMIT = 150 * 1024;

for (const language of ["en", "hi"]) {
  test(`the first page needs at most 150 KB of HTML, CSS and fonts (${language})`, async ({ page }) => {
    const network = await page.context().newCDPSession(page);
    await network.send("Network.enable");
    const kinds = new Map<string, string>();
    let total = 0;
    network.on("Network.responseReceived", ({ requestId, type }) => kinds.set(requestId, type));
    network.on("Network.loadingFinished", ({ requestId, encodedDataLength }) => {
      if (["Document", "Stylesheet", "Font"].includes(kinds.get(requestId) ?? "")) total += encodedDataLength;
    });
    await page.goto(`/${language}`, { waitUntil: "networkidle" });
    expect([...kinds.values()]).toEqual(expect.arrayContaining(["Document", "Stylesheet", "Font"]));
    expect(total).toBeLessThanOrEqual(LIMIT);
  });
}
