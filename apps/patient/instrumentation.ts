/** Stops the server at start, instead of failing every visitor, when its configuration cannot work. */
export async function register() {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  (await import("@/lib/patient-api")).apiTarget();
  // Next.js writes 127.0.0.1 and ::1 as "localhost" in the proxy's URLs, then takes its own rewrites for another server,
  // calls that over the network and loses the visitor's Host.
  if (/^(127\.|\[?::1)/.test(process.env.HOSTNAME ?? "")) throw new Error("HOSTNAME must be a name or 0.0.0.0, such as localhost");
}
