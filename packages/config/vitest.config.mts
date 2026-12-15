import { unitTests } from "./vitest.mjs";

export default unitTests(import.meta.url, { environment: "node" });
