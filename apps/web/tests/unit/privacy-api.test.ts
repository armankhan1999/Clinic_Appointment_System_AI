import { beforeEach, describe, expect, it } from "vitest";

import { setCsrfToken } from "@/lib/api/staff-client";
import { getRetention, retentionFloor, updateContacts, updateRetention } from "@/lib/api/privacy";
import { ApiError } from "@slotsense/api-client/errors";

import { jsonResponse, stubFetch } from "./helpers";

// E02-S01-AC2: a log period below 365 days is refused with the floor; AC4: a branch admin gets 403. Saves carry
// the ETag they were read at.

const problem = (status: number, body: Record<string, unknown>) =>
  jsonResponse(status, { type: "about:blank", title: "x", status, ...body }, { "Content-Type": "application/problem+json" });

const policies = {
  policies: [
    { data_category: "audit_log", class_code: "RC-AUDIT", floor_days: 365, default_days: null, period_days: null, action: "delete", status: "default" },
  ],
};

describe("the privacy settings API", () => {
  beforeEach(() => setCsrfToken("tok"));

  it("saves retention with the ETag it was read at", async () => {
    const { calls } = stubFetch([jsonResponse(200, policies, { ETag: '"1"' }), jsonResponse(200, policies, { ETag: '"2"' })]);

    const read = await getRetention();
    const saved = await updateRetention([{ data_category: "audit_log", period_days: 400, action: "delete" }], read.etag ?? "");

    expect(calls[1].url).toBe("/api/v1/retention-policies");
    expect(calls[1].method).toBe("PUT");
    expect(calls[1].headers["if-match"]).toBe('"1"');
    expect(saved.etag).toBe('"2"');
  });

  it("maps RETENTION_BELOW_MINIMUM to the category and its floor", async () => {
    stubFetch([
      problem(422, {
        code: "RETENTION_BELOW_MINIMUM",
        detail: "audit_log must be kept at least 365 days.",
        data_category: "audit_log",
        minimum_days: 365,
      }),
    ]);

    const error = await updateRetention([{ data_category: "audit_log", period_days: 364, action: "delete" }], '"1"').catch(
      (caught: unknown) => caught,
    );

    expect(retentionFloor(error)).toEqual({ category: "audit_log", minimumDays: 365 });
    expect(retentionFloor(new ApiError({ status: 422, code: "VALIDATION_ERROR" }))).toBeNull();
  });

  it("surfaces 403 for a role without the DPO permission and sends nothing it was not given", async () => {
    const { calls } = stubFetch([problem(403, { code: "FORBIDDEN", detail: "Not allowed" })]);

    const error = await updateContacts({ dpo: { name: "Meena", email: "dpo@h.example", phone: null, is_public: true } }, '"3"').catch(
      (caught: unknown) => caught,
    );

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("FORBIDDEN");
    expect(calls[0].body).toEqual({
      dpo: { name: "Meena", email: "dpo@h.example", phone: null, is_public: true },
    });
  });
});
