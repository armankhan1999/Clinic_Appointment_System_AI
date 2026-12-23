// Runs before the app's own browser code. Zod compiles each object parser with `new Function` after probing for it;
// the nonce CSP blocks that and the browser files a violation report. Zod 4 keeps its settings in this global and
// adopts an object already there (zod/v4/core/core.js), so `jitless` is set without loading Zod on the first page,
// which has a 160 KB script budget. tests/unit/zod-jitless.test.ts fails if a Zod release reads it elsewhere.
const zodGlobal = globalThis as typeof globalThis & { __zod_globalConfig?: Record<string, unknown> };
zodGlobal.__zod_globalConfig = { ...zodGlobal.__zod_globalConfig, jitless: true };

export {};
