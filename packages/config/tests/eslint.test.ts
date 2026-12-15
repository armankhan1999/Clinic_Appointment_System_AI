import { fileURLToPath } from "node:url";

import { ESLint } from "eslint";
import { describe, expect, it } from "vitest";

const repository = fileURLToPath(new URL("../../../", import.meta.url));

/** Lints source text with the configuration the given workspace really uses. */
async function rulesBroken(workspace: string, code: string): Promise<(string | null)[]> {
  const cwd = `${repository}${workspace}`;
  const [result] = await new ESLint({ cwd }).lintText(code, { filePath: `${cwd}/src/probe.tsx` });
  return result.messages.map((message) => message.ruleId);
}

const RAW_HTML = `export function Note({ html }: { html: string }) {
  return <p dangerouslySetInnerHTML={{ __html: html }} />;
}
`;
const INNER_HTML = `export function show(node: HTMLElement, html: string) {
  node.innerHTML = html;
}
`;
const UNSAFE_REGEXP = `export const pattern = (input: string) => new RegExp(input);
`;

// P7-S10-AC3 and P7-S01: the security rules hold in every workspace, not only where they were first added.
describe.each(["apps/web", "apps/ops", "apps/site", "packages/ui", "packages/api-client"])("%s", (workspace) => {
  it("refuses raw HTML and flags regular expressions built from input", { timeout: 60_000 }, async () => {
    expect(await rulesBroken(workspace, RAW_HTML)).toContain("react/no-danger");
    expect(await rulesBroken(workspace, INNER_HTML)).toContain("no-restricted-syntax");
    expect(await rulesBroken(workspace, UNSAFE_REGEXP)).toContain("security/detect-non-literal-regexp");
  });
});
