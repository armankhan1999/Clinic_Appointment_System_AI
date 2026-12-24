import { ApiError } from "@slotsense/api-client/errors";
import { describe, expect, it } from "vitest";

import { fieldMessages } from "@/lib/api/insurance";

// E20-S09-AC2: a validity of 0 or over 90 days comes back as 422 VALIDATION_ERROR naming the field.
describe("insurance settings field errors", () => {
  it("maps the validity problem and nested payer list pointers to form fields", () => {
    const error = new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      details: {
        field_problems: [
          { pointer: "/validity_days", code: "out_of_range", message: "An estimate is valid for 1 to 90 days." },
          { pointer: "/checklist/2/name", code: "not_plain_text", message: "Remove hidden or control characters." },
          { pointer: "/checklist/2/name", code: "blank", message: "A second problem on the same field is not shown." },
        ],
      },
    });

    expect(fieldMessages(error)).toEqual({
      validity_days: "An estimate is valid for 1 to 90 days.",
      "checklist.2.name": "Remove hidden or control characters.",
    });
  });

  it("gives nothing for errors that name no field", () => {
    expect(fieldMessages(new ApiError({ status: 412, code: "PRECONDITION_FAILED" }))).toEqual({});
    expect(fieldMessages(new Error("offline"))).toEqual({});
  });
});
