import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";
import pluginSecurity from "eslint-plugin-security";

/** @param {string} what */
const rawHtml = (what) =>
  `P7-S10-AC3: ${what} inserts raw HTML. Render untrusted text as plain text; raw HTML goes only through the future reviewed sanitiser component.`;

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  pluginSecurity.configs.recommended,
  {
    rules: {
      // Off at first: it flags every variable[key] access (P7-S01-T01 scanner plan).
      "security/detect-object-injection": "off",
      "no-eval": "error",
      "no-implied-eval": "error",
      "no-new-func": "error",
      "react/jsx-no-script-url": "error",
      "no-script-url": "error",
      "react/jsx-no-target-blank": "error",
      // P7-S10-AC3: untrusted text renders as plain text. Raw HTML is allowed only in the one reviewed sanitiser
      // component, which does not exist yet; it will add itself here as the single exception.
      // "*" also checks custom components, which can pass the prop through to a DOM element.
      "react/no-danger": ["error", { customComponentNames: ["*"] }],
      "no-restricted-syntax": [
        "error",
        {
          selector:
            "ObjectExpression > Property:matches([key.name='dangerouslySetInnerHTML'], [key.value='dangerouslySetInnerHTML'])",
          message: rawHtml("A dangerouslySetInnerHTML prop"),
        },
        {
          selector:
            "AssignmentExpression:matches([left.property.name=/^(innerHTML|outerHTML)$/], [left.property.value=/^(innerHTML|outerHTML)$/])",
          message: rawHtml("Assigning innerHTML or outerHTML"),
        },
        {
          selector:
            "CallExpression:matches([callee.property.name='insertAdjacentHTML'], [callee.property.value='insertAdjacentHTML'])",
          message: rawHtml("insertAdjacentHTML"),
        },
        {
          selector:
            "MemberExpression[object.name='document']:matches([property.name=/^(write|writeln)$/], [property.value=/^(write|writeln)$/])",
          message: rawHtml("document.write"),
        },
      ],
    },
  },
  // Tests hold javascript: URLs as attack payloads to prove they are refused; app code stays checked.
  {
    files: ["tests/**"],
    rules: { "no-script-url": "off" },
  },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    "playwright-report/**",
    "test-results/**",
  ]),
]);

export default eslintConfig;

/** The same rules for packages/*, minus the one that looks for the pages of an app. */
export const packageConfig = defineConfig([...eslintConfig, { rules: { "@next/next/no-html-link-for-pages": "off" } }]);
