"use client";

import { isApiError } from "@slotsense/api-client/errors";
import { localePath, type Locale } from "@slotsense/i18n/locales";
import { useState } from "react";

import { patientApi } from "@/lib/browser-api";

/** Ends the session on the server; the cookie goes with it. A session that has already ended is signed out too. */
export function SignOutButton({ locale, label, failed }: { locale: Locale; label: string; failed: string }) {
  const [problem, setProblem] = useState(false);
  async function signOut() {
    setProblem(false);
    try {
      await patientApi.apiRequestNoContent("/session/logout", { method: "POST", redirectOn401: false });
    } catch (error) {
      if (!isApiError(error) || error.status !== 401) {
        setProblem(true);
        if (!isApiError(error)) throw error;
        return;
      }
    }
    window.location.assign(localePath(locale, "/"));
  }
  return (
    <>
      <button
        type="button"
        onClick={() => void signOut()}
        className="min-h-11 font-medium text-link underline underline-offset-4"
      >
        {label}
      </button>
      {problem && (
        <span role="alert" className="text-body-sm font-medium">
          {failed}
        </span>
      )}
    </>
  );
}
