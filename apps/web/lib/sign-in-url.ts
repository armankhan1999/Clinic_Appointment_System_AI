import { loginUrlFor } from "@slotsense/api-client/navigation";

/** Why the person is sent to sign in. The sign-in page reads only these words from the URL (P3-S01-AC3). */
export type SignInReason = "ended" | "confirm";

export function signInUrlFor(currentPath: string, reason: SignInReason): string {
  const url = loginUrlFor(currentPath);
  return `${url}${url.includes("?") ? "&" : "?"}reason=${reason}`;
}
