/**
 * The addresses that have a page: the folders of app/[lang], which tests/unit/pages.test.ts compares with this list.
 * proxy.ts answers every other address with the missing page, because notFound() of Next.js would send an empty page
 * that only fills once its scripts have run.
 */
export const PAGES: ReadonlySet<string> = new Set(["/", "/book", "/claim", "/doctors", "/family", "/login", "/rights"]);

/** Pages with a part of the address that varies, by their folder, and the addresses each of them answers. */
export const PAGE_PATTERNS: ReadonlyMap<string, RegExp> = new Map([["/doctors/[slug]", /^\/doctors\/[a-z0-9-]{3,80}$/]]);

export const isPage = (path: string): boolean => PAGES.has(path) || [...PAGE_PATTERNS.values()].some((pattern) => pattern.test(path));

/** Pages that only proxy.ts can choose: their own addresses are not in the list, so they lead to the missing page. */
export const MISSING_PAGE = "/missing";
export const NO_HOSPITAL_PAGE = "/no-hospital";
