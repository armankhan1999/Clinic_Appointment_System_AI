import { beforeEach, describe, expect, it } from "vitest";

import { setCsrfToken } from "@/lib/api/staff-client";
import { approveFixedText, getFixedTexts, proposeFixedText, textKeys, type TextVersion } from "@/lib/api/texts";
import { ApiError } from "@slotsense/api-client/errors";

import { jsonResponse, stubFetch } from "./helpers";

// E10-S05-AC3: an English wording is approved by a second person, the Hindi is drafted by the model, and until
// someone approves the Hindi the patients get the English.

const ENGLISH = "Our assistant is resting. Tap 'Talk to staff' and our front desk will reply within the hour.";
const HINDI = "हमारा सहायक अभी आराम कर रहा है।";

const version = (over: Partial<TextVersion>): TextVersion => ({
  id: "t-1",
  text: ENGLISH,
  status: "approved",
  by_you: false,
  created_at: "2026-12-23T09:00:00Z",
  version: 2,
  ...over,
});

const menu = {
  key: "menu",
  english: { locale: "en", served: ENGLISH, source: "hospital", approved: version({}), draft: null },
  translation: {
    locale: "hi",
    served: ENGLISH,
    source: "english_stand_in",
    approved: null,
    draft: version({ id: "t-2", text: HINDI, status: "machine_draft", version: 1 }),
  },
  stand_in: true,
};

const problem = (status: number, code: string, detail: string) =>
  jsonResponse(status, { type: "about:blank", title: code, status, detail, code }, {
    "Content-Type": "application/problem+json",
  });

describe("the fixed texts API", () => {
  beforeEach(() => setCsrfToken("tok"));

  it("lists each text with its wording in the chosen language and says when English stands in", async () => {
    const { calls } = stubFetch([jsonResponse(200, { items: [menu] })]);

    const { items } = await getFixedTexts("hi");

    expect(calls[0].url).toBe("/api/v1/tenant/texts?locale=hi");
    expect(items[0].stand_in).toBe(true);
    expect(items[0].translation?.source).toBe("english_stand_in");
    expect(items[0].translation?.draft?.status).toBe("machine_draft");
    expect(textKeys.list("hi")).toEqual(["fixed-texts", "hi"]);
  });

  it("proposes a wording once per form, whatever the retries", async () => {
    const { calls } = stubFetch([jsonResponse(201, menu)]);

    await proposeFixedText("menu", "en", ENGLISH, "key-1");

    expect(calls[0]).toMatchObject({ method: "POST", url: "/api/v1/tenant/texts" });
    expect(calls[0].headers["idempotency-key"]).toBe("key-1");
    expect(calls[0].body).toEqual({ key: "menu", locale: "en", text: ENGLISH });
  });

  it("approves the draft at the version it was read and reports the machine drafts", async () => {
    const { calls } = stubFetch([
      jsonResponse(200, { item: menu, machine_drafts: { hi: "drafted", mr: "unavailable" } }, { ETag: '"2"' }),
    ]);

    const { data, etag } = await approveFixedText(version({ id: "t-9", status: "draft", version: 4 }));

    expect(calls[0]).toMatchObject({ method: "POST", url: "/api/v1/tenant/texts/t-9/approve" });
    expect(calls[0].headers["if-match"]).toBe('"4"');
    expect(data.machine_drafts).toEqual({ hi: "drafted", mr: "unavailable" });
    expect(etag).toBe('"2"');
  });

  it.each([
    [403, "SEGREGATION_OF_DUTIES", "Someone other than its author must approve this text."],
    [412, "PRECONDITION_FAILED", "The text changed since you read it."],
  ])("passes a %i %s refusal to the screen", async (status, code, detail) => {
    stubFetch([problem(status, code, detail)]);

    const refused = await approveFixedText(version({ status: "draft" })).catch((error: unknown) => error);

    expect(refused).toBeInstanceOf(ApiError);
    expect(refused).toMatchObject({ status, code });
  });
});
