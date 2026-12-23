import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DoctorQueue } from "@/features/queue/doctor-queue";

import { jsonResponse, sessionBody, stubFetch, type StubbedCall } from "./helpers";
import { renderWithProviders } from "./render";

/*
 * E13-S02-AC5: on a dropped connection Call next shows Not saved with Retry, nothing changes on screen without a
 * server answer, and Retry repeats the same Idempotency-Key; the next intent gets a new key.
 */

const token = (id: string, label: string, status: string) => ({
  token_id: id,
  label,
  kind: "appointment",
  status,
  doctor_id: "d-1",
  branch_id: "b-1",
  appointment_id: null,
  service_date: "2031-03-17",
  arrived_opd_at: "2031-03-17T04:00:00Z",
  version: 1,
});
const entry = (position: number, id: string, label: string, status: string, name: string) => ({
  position,
  token: token(id, label, status),
  patient_name: name,
  booked_at: null,
});
const dropped = () => Promise.reject(new TypeError("Failed to fetch"));

describe("doctor queue on a flaky connection", () => {
  it("shows Not saved, keeps the last known board and retries with the same key", async () => {
    let called = false;
    const answers: Array<"drop" | "ok"> = ["drop", "ok", "ok"];
    const { calls } = stubFetch((call: StubbedCall) => {
      if (call.url === "/api/v1/auth/me") return jsonResponse(200, sessionBody());
      if (call.url.startsWith("/api/v1/queue?")) {
        const waiting = called ? [entry(1, "t-2", "OPD-002", "waiting", "Second Patient")] : [entry(1, "t-1", "OPD-001", "waiting", "First Patient"), entry(2, "t-2", "OPD-002", "waiting", "Second Patient")];
        const withDoctor = called ? [entry(1, "t-1", "OPD-001", "called", "First Patient")] : [];
        return jsonResponse(200, { items: waiting, with_doctor: withDoctor, recall: [] });
      }
      if (call.method === "POST" && call.url === "/api/v1/queue/doctors/d-1/call-next") {
        if (answers.shift() === "drop") return dropped();
        called = true;
        return jsonResponse(200, token("t-1", "OPD-001", "called"));
      }
      throw new Error(`unexpected ${call.method} ${call.url}`);
    });

    renderWithProviders(<DoctorQueue branchId="b-1" doctorId="d-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Call next" }));

    expect(await screen.findByText("Not saved: Call next")).toBeTruthy();
    expect(screen.getByText("Nobody yet. Call the next patient.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Start OPD-001" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("button", { name: "Start OPD-001" })).toBeTruthy();
    await waitFor(() => expect(screen.queryByText("Not saved: Call next")).toBeNull());

    const posts = calls.filter((call) => call.method === "POST");
    expect(posts).toHaveLength(2);
    expect(posts[0].body).toEqual({ branch_id: "b-1" });
    expect(posts[0].headers["idempotency-key"]).toBeTruthy();
    expect(posts[1].headers["idempotency-key"]).toBe(posts[0].headers["idempotency-key"]);

    fireEvent.click(screen.getByRole("button", { name: "Call next" }));
    await waitFor(() => expect(calls.filter((call) => call.method === "POST")).toHaveLength(3));
    const third = calls.filter((call) => call.method === "POST")[2];
    expect(third.headers["idempotency-key"]).not.toBe(posts[0].headers["idempotency-key"]);
  });

  it("gives every target at least 44 px and an accessible name with the token", async () => {
    stubFetch((call: StubbedCall) => {
      if (call.url === "/api/v1/auth/me") return jsonResponse(200, sessionBody());
      if (call.url.startsWith("/api/v1/queue?")) {
        return jsonResponse(200, {
          items: [entry(1, "t-3", "OPD-003", "waiting", "Third Patient")],
          with_doctor: [entry(1, "t-1", "OPD-001", "called", "First Patient")],
          recall: [entry(1, "t-2", "OPD-002", "skipped", "Second Patient")],
        });
      }
      throw new Error(`unexpected ${call.method} ${call.url}`);
    });
    renderWithProviders(<DoctorQueue branchId="b-1" doctorId="d-1" />);
    await screen.findByRole("button", { name: "Start OPD-001" });
    for (const name of ["Call next", "Start OPD-001", "Skip OPD-001", "Recall OPD-002", "Left OPD-002 without being seen"]) {
      const button = screen.getByRole("button", { name });
      expect(button.className).toMatch(/\bh-1[14]\b/);
    }
  });
});
