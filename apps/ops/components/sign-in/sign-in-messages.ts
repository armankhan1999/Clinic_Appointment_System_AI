import type { ApiError } from "@slotsense/api-client/errors";

export type SignInMessage = { title: string; body: string; showReference: boolean };

function minutesUntil(instant: string | null, now: Date): string {
  const until = instant ? new Date(instant).getTime() : Number.NaN;
  if (Number.isNaN(until)) return "Try again later";
  const minutes = Math.max(1, Math.ceil((until - now.getTime()) / 60_000));
  return `Try again in about ${minutes} minute${minutes === 1 ? "" : "s"}`;
}

/** A failed password step, in words an operator can act on, without saying which part was wrong. */
export function loginErrorMessage(error: ApiError, now: Date = new Date()): SignInMessage {
  switch (error.code) {
    case "UNAUTHENTICATED":
      return {
        title: "Email or password is incorrect",
        body: "Check both and try again. After 5 wrong tries, sign-in is locked for 15 minutes.",
        showReference: false,
      };
    case "ACCOUNT_LOCKED":
      return {
        title: "Sign-in is locked for now",
        body: `Too many wrong passwords or codes were tried. ${minutesUntil(error.lockedUntil, now)}.`,
        showReference: false,
      };
    case "RATE_LIMITED":
      return error.message.toLowerCase().includes("code")
        ? { title: "No new code for now", body: error.message, showReference: false }
        : {
            title: "Too many sign-in attempts",
            body: "Sign-in is paused for this computer. Wait a minute, then try again.",
            showReference: false,
          };
    case "PROVIDER_UNAVAILABLE":
      return {
        title: "We couldn't send the code",
        body: "The email service didn't answer. Try again in a few minutes.",
        showReference: true,
      };
    case "SERVICE_UNAVAILABLE":
      return {
        title: "Operator sign-in isn't set up on this server",
        body: "Ask the platform owner to finish the operations server setup.",
        showReference: true,
      };
    default:
      return { title: "Couldn't sign in", body: error.message, showReference: true };
  }
}

/** The same for the code step. `null` means: this sign-in is over, go back to the password. */
export function codeErrorMessage(error: ApiError, now: Date = new Date()): SignInMessage | null {
  if (error.code === "LOGIN_STATE_INVALID") return null;
  if (error.code !== "OTP_INVALID") return loginErrorMessage(error, now);
  const left = error.details.attempts_left;
  return {
    title: "That code is not right",
    body: `Use the code from the newest email.${typeof left === "number" ? ` ${left} ${left === 1 ? "try" : "tries"} left.` : ""}`,
    showReference: false,
  };
}
