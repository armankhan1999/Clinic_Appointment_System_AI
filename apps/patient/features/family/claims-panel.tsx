"use client";

import { isApiError } from "@slotsense/api-client/errors";
import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { ShieldAlert } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { z } from "zod";

import { patientApi } from "@/lib/browser-api";
import { problemText } from "@/lib/problem-text";
import { languageOf } from "@/lib/text";

/** An open profile claim as GET /family/claims answers it (`ClaimOut` in clinic/patients/api/patient.py). */
const claimSchema = z.object({
  claim_id: z.string(),
  role: z.enum(["claimant", "caregiver"]),
  /** `held`: only the front desk can decide it now (D-92, security review). */
  status: z.enum(["pending", "disputed", "held"]),
  completes_at: z.string(),
  person_id: z.string().nullable(),
  person_name: z.string().nullable(),
  time_zone: z.string(),
  /** To a caregiver: a caregiver objected already, so the front desk decides it. */
  objected: z.boolean(),
});
export const claimsSchema = z.object({ claims: z.array(claimSchema) });
export type OpenClaim = z.infer<typeof claimSchema>;

type ClaimTexts = Messages["patient"]["family"]["claims"];

interface ClaimsPanelProps {
  locale: string;
  texts: ClaimTexts;
  problems: Messages["problems"];
  claims: OpenClaim[];
}

/**
 * Claims waiting out their dispute window (E06-S06, D-92): a caregiver can object to a claim of a person on their
 * number, and the claimant can cancel their own.
 */
export function ClaimsPanel({ locale, texts, problems, claims }: ClaimsPanelProps) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [said, setSaid] = useState<{ message: string; failed: boolean } | null>(null);

  if (claims.length === 0) return null;

  async function act(claim: OpenClaim) {
    setBusy(claim.claim_id);
    setSaid(null);
    const caregiver = claim.role === "caregiver";
    try {
      if (caregiver) {
        await patientApi.apiRequest(`/family/claims/${claim.claim_id}/dispute`, claimSchema, { method: "POST" });
      } else {
        await patientApi.apiRequestNoContent(`/family/claims/${claim.claim_id}/cancel`, { method: "POST" });
      }
      setSaid({ message: caregiver ? texts.disputed : texts.cancelled, failed: false });
      router.refresh();
    } catch (error) {
      if (!isApiError(error)) {
        setSaid({ message: problems.UNKNOWN, failed: true });
        throw error;
      }
      const reason = typeof error.details.reason === "string" ? error.details.reason : "";
      const known: Record<string, string> = texts.problems;
      setSaid({ message: Object.hasOwn(known, reason) ? known[reason] : problemText(problems, error.code), failed: true });
    } finally {
      setBusy(null);
    }
  }

  return (
    <section aria-labelledby="claims-title" className="space-y-3 rounded-lg border border-status-attention-edge bg-status-attention-bg p-4 md:p-6">
      <h2 id="claims-title" className="flex items-center gap-2 text-title font-medium">
        <ShieldAlert aria-hidden className="size-5 text-status-attention" />
        {texts.title}
      </h2>
      <ul className="space-y-4">
        {claims.map((claim) => {
          const until = new Intl.DateTimeFormat(`${locale}-IN`, {
            dateStyle: "medium",
            timeStyle: "short",
            timeZone: claim.time_zone,
          }).format(new Date(claim.completes_at));
          const name = claim.person_name ?? "";
          const text = {
            caregiver: { pending: texts.caregiverPending, disputed: texts.caregiverDisputed, held: texts.caregiverHeld },
            claimant: { pending: texts.claimantPending, disputed: texts.claimantDisputed, held: texts.claimantHeld },
          }[claim.role][claim.objected ? "disputed" : claim.status];
          const parts = text.replace("{until}", until).split("{name}");
          // A caregiver can object to a held claim too, until one has: the desk sees the objection when it decides.
          const canAct = claim.role === "claimant" || (claim.status !== "disputed" && !claim.objected);
          return (
            <li key={claim.claim_id} className="space-y-2">
              <p>
                {parts.map((part, index) => (
                  <span key={index}>
                    {index > 0 && (
                      <span className="font-medium" lang={languageOf(name)}>
                        {name}
                      </span>
                    )}
                    {part}
                  </span>
                ))}
              </p>
              {canAct && (
                <button
                  type="button"
                  disabled={busy !== null}
                  aria-busy={busy === claim.claim_id}
                  onClick={() => void act(claim)}
                  className={cn(buttonVariants({ variant: claim.role === "caregiver" ? "default" : "outline" }), "min-h-11")}
                >
                  {busy === claim.claim_id ? texts.working : claim.role === "caregiver" ? texts.dispute : texts.cancel}
                </button>
              )}
            </li>
          );
        })}
      </ul>
      <p role={said?.failed ? "alert" : "status"} className="font-medium empty:hidden">
        {said?.message}
      </p>
    </section>
  );
}
