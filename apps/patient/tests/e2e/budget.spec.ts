import { expect, test } from "./browser";

// LLD 12.16: what the first page sends over the network, compressed. The JavaScript limit is D-83.
const PAGE_LIMIT = 150 * 1024;
const SCRIPT_LIMIT = 160 * 1024;

for (const language of ["en", "hi"]) {
  test(`the first page needs at most 150 KB of HTML, CSS and fonts and 160 KB of JavaScript (${language})`, async ({
    page,
  }) => {
    const network = await page.context().newCDPSession(page);
    await network.send("Network.enable");
    const kinds = new Map<string, string>();
    const sizes = new Map<string, number>();
    network.on("Network.responseReceived", ({ requestId, type }) => kinds.set(requestId, type));
    network.on("Network.loadingFinished", ({ requestId, encodedDataLength }) => {
      const kind = kinds.get(requestId) ?? "";
      sizes.set(kind, (sizes.get(kind) ?? 0) + encodedDataLength);
    });
    await page.goto(`/${language}`, { waitUntil: "networkidle" });
    const sent = (...wanted: string[]) => wanted.reduce((sum, kind) => sum + (sizes.get(kind) ?? 0), 0);

    expect([...kinds.values()]).toEqual(expect.arrayContaining(["Document", "Stylesheet", "Font", "Script"]));
    expect(sent("Document", "Stylesheet", "Font")).toBeLessThanOrEqual(PAGE_LIMIT);
    expect(sent("Script")).toBeLessThanOrEqual(SCRIPT_LIMIT);
  });
}
