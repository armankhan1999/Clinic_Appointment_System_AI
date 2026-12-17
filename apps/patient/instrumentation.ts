/** Stops the server at start, instead of failing every visitor, when it does not know where the API is. */
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") (await import("@/lib/patient-api")).apiTarget();
}
