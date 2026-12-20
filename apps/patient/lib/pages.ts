/**
 * The addresses that have a page: the folders of app/[lang], which tests/unit/pages.test.ts compares with this list.
 * proxy.ts answers every other address with the missing page, because notFound() of Next.js would send an empty page
 * that only fills once its scripts have run.
 */
export const PAGES: ReadonlySet<string> = new Set(["/", "/book", "/family", "/login"]);

/** Pages that only proxy.ts can choose: their own addresses are not in the list, so they lead to the missing page. */
export const MISSING_PAGE = "/missing";
export const NO_HOSPITAL_PAGE = "/no-hospital";
