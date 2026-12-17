/*
 * `next build` leaves static files out of the standalone server, because a CDN can serve them. The container
 * image serves them itself (LLD 12.2), so they are copied next to server.js.
 */
import { cpSync } from "node:fs";
import { fileURLToPath } from "node:url";

const app = fileURLToPath(new URL("../", import.meta.url));
cpSync(`${app}.next/static`, `${app}.next/standalone/apps/patient/.next/static`, { recursive: true });
