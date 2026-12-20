import type { ApiError } from "@slotsense/api-client/errors";

export type SignInMessage = { title: string; body: string; showReference: boolean };

/** Why the person sees the sign-in page. Only these words are read from the URL, never text. */
export const ARRIVAL_NOTES = {
  ended: {
    title: "Your session has ended",
    body: "You are signed out after 60 minutes without activity, 12 hours after signing in, or when an admin changes your account. Sign in to go on.",
  },
  confirm: {
    title: "Please confirm it's you",
    body: "That change needs a sign-in from the last few minutes. Sign in, then make the change again.",
  },
  invited: { title: "Your password is set", body: "Sign in with your work email. We'll send a code to it." },
} as const;

export type Arrival = keyof typeof ARRIVAL_NOTES;

export function arrivalNote(reason: string | null): (typeof ARRIVAL_NOTES)[Arrival] | null {
  return reason !== null && Object.hasOwn(ARRIVAL_NOTES, reason) ? ARRIVAL_NOTES[reason as Arrival] : null;
}

/** OTP_INVALID names how many codes may still be tried, when the answer carries it. */
function attemptsLeft(error: ApiError): number | null {
  const value = error.details.attempts_left;
  return typeof value === "number" ? value : null;
}

function minutesUntil(instant: string | null, now: Date): string {
  const until = instant ? new Date(instant).getTime() : Number.NaN;
  if (Number.isNaN(until)) return "Try again later";
  const minutes = Math.max(1, Math.ceil((until - now.getTime()) / 60_000));
  return `Try again in about ${minutes} minute${minutes === 1 ? "" : "s"}`;
}

/** Turns a failed sign-in into a message a receptionist can act on, without revealing which part was wrong. */
export function loginErrorMessage(error: ApiError, now: Date = new Date(), kind: "username" | "email" = "username"): SignInMessage {
  switch (error.code) {
    case "UNAUTHENTICATED":
      return {
        title: kind === "email" ? "Email or password is incorrect" : "Username or password is incorrect",
        body: "Check both and try again. After 5 wrong tries the account is locked for 15 minutes.",
        showReference: false,
      };
    case "ACCOUNT_LOCKED":
      return kind === "email"
        ? {
            title: "Sign-in is locked for now",
            body: `Too many wrong passwords or codes were tried. ${minutesUntil(error.lockedUntil, now)}.`,
            showReference: false,
          }
        : {
            title: "This account is locked",
            body: `Too many wrong passwords were tried. ${minutesUntil(error.lockedUntil, now)}, or ask a clinic admin to unlock it.`,
            showReference: false,
          };
    case "RATE_LIMITED":
      return kind === "email" && error.message.toLowerCase().includes("code")
        ? { title: "No new code for now", body: error.message, showReference: false }
        : {
            title: "Too many sign-in attempts",
            body: "Sign-in is paused for this computer. Wait a minute, then try again.",
            showReference: false,
          };
    case "PROVIDER_UNAVAILABLE":
      return { title: "Sign-in is unavailable right now", body: "Please try again in a few minutes.", showReference: true };
    case "LEGACY_LOGIN_DISABLED":
      return {
        title: "Usernames no longer work here",
        body: "Sign in with your work email. If you have no invitation yet, ask your admin for one.",
        showReference: false,
      };
    default:
      return { title: "Couldn't sign in", body: error.message, showReference: true };
  }
}

/** The same for the code step. `null` means: this sign-in is over, go back to the password. */
export function codeErrorMessage(error: ApiError, now: Date = new Date()): SignInMessage | null {
  if (error.code === "LOGIN_STATE_INVALID") return null;
  if (error.code !== "OTP_INVALID") return loginErrorMessage(error, now, "email");
  const left = attemptsLeft(error);
  return {
    title: "That code is not right",
    body: `Use the code from the newest email.${left === null ? "" : ` ${left} ${left === 1 ? "try" : "tries"} left.`}`,
    showReference: false,
  };
}
