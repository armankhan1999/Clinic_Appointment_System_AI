import { z } from "zod";

import { apiRequest, apiRequestWithEtag } from "./staff-client";

/*
 * The front desk's review of profile claims (E06-S06, D-92; backend LLD 7.3 /profile-claims): claims a caregiver
 * disputed during the dispute window, claims held for the desk, and claims refused after three mismatched attempts.
 */

export const claimReviewSchema = z.object({
  claim_id: z.string(),
  /** `dispute`: a caregiver objected; `held`: only the desk may decide it (see `hold_reason`); `refused`: three
   * wrong attempts, no person was matched. */
  kind: z.enum(["dispute", "held", "refused"]),
  status: z.enum(["disputed", "held", "refused", "completed", "cancelled", "rejected"]),
  person_id: z.string().nullable(),
  person_name: z.string().nullable(),
  claimant_last4: z.string().nullable(),
  disputed_by_last4: z.string().nullable(),
  created_at: z.string(),
  completes_at: z.string().nullable(),
  disputed_at: z.string().nullable(),
  hold_reason: z.enum(["caregivers_not_told", "earlier_dispute", "contested"]).nullable(),
});
export type ClaimReview = z.infer<typeof claimReviewSchema>;

const claimReviewPageSchema = z.object({
  items: z.array(claimReviewSchema),
  next_cursor: z.string().nullable(),
  /** Per claim id, the If-Match of its uphold or reject. */
  etags: z.record(z.string(), z.string()),
});

export const getProfileClaims = (cursor: string | null, signal?: AbortSignal) =>
  apiRequest(`/profile-claims?status=waiting${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`, claimReviewPageSchema, {
    signal,
  });

/** 412 when the claim changed after it was read; 409 when it is already decided. */
export const decideProfileClaim = (id: string, etag: string, decision: { uphold: true } | { reason: string }) =>
  apiRequestWithEtag(
    `/profile-claims/${encodeURIComponent(id)}/${"uphold" in decision ? "uphold" : "reject"}`,
    claimReviewSchema,
    "uphold" in decision ? { method: "POST", ifMatch: etag } : { method: "POST", body: { reason: decision.reason }, ifMatch: etag },
  );
