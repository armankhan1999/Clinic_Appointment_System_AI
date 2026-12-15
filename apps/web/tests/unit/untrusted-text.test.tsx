import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AuditLog } from "@/features/admin/audit/audit-log";
import { FaqEditor } from "@/features/admin/faq/faq-editor";
import { BookingFlow } from "@/features/booking/booking-flow";
import { AppointmentRow } from "@/features/today/appointment-row";
import { AttentionPanel } from "@/features/today/attention-panel";
import type { Appointment } from "@/lib/api/schemas";

import { jsonResponse, sessionBody, stubFetch, type StubbedCall } from "./helpers";
import { appointment, renderWithProviders } from "./render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/admin/audit",
  useSearchParams: () => new URLSearchParams(),
}));

/*
 * P7-S10-AC3: patient, staff and AI-produced text that contains markup is shown as plain text. If any of
 * these values were inserted as HTML, the browser would build an <img onerror> or <script> element.
 */
const IMG = "<img src=x onerror=alert(1)>";
const SCRIPT = "<script>alert(1)</script>";

function expectNoInjectedElements() {
  expect(document.body.querySelectorAll("img, script")).toHaveLength(0);
  expect(document.body.querySelector("[onerror]")).toBeNull();
}

const page = <T,>(items: T[]) => ({ items, page: 1, page_size: 100, total: items.length });

describe("P7-S10-AC3: markup in untrusted text renders as plain text", () => {
  it("shows a patient name, phone and reason code containing markup as text in an appointment row", () => {
    renderWithProviders(
      <ol>
        <AppointmentRow
          appointment={
            appointment({
              patient: { id: "p-1", full_name: IMG, phone: SCRIPT },
              staff_attention: { reason: IMG, at: "2030-01-09T04:00:00Z" },
            }) as Appointment
          }
          isAdmin={false}
        />
      </ol>,
    );

    const row = screen.getByRole("listitem");
    expect(within(row).getByText(IMG).textContent).toBe(IMG);
    expect(within(row).getByText(SCRIPT).textContent).toBe(SCRIPT);
    expect(row.textContent).toContain(`Call the patient: ${IMG}`);
    expectNoInjectedElements();
  });

  it("shows patient names and reason codes containing markup as text in the attention panel", async () => {
    stubFetch([
      jsonResponse(200, {
        tickets: [{ id: "t-1", reason: SCRIPT, created_at: "2030-01-09T04:00:00Z", patient: { id: "p-2", full_name: IMG, phone: null } }],
        alerts: [
          { id: "a-1", created_at: "2030-01-09T04:00:00Z", patient: { id: "p-3", full_name: SCRIPT, phone: null }, telegram_user_id: 77 },
        ],
        flagged: [appointment({ patient: { id: "p-1", full_name: IMG, phone: null }, staff_attention: { reason: IMG, at: "2030-01-09T04:00:00Z" } })],
      }),
    ]);
    renderWithProviders(<AttentionPanel />);

    const panel = await screen.findByRole("region", { name: /Needs attention/ });
    const [alert, ticket, flagged] = within(panel).getAllByRole("listitem");
    expect(within(alert).getByText(SCRIPT)).toBeTruthy();
    expect(within(ticket).getByText(SCRIPT)).toBeTruthy();
    expect(within(ticket).getByText(IMG)).toBeTruthy();
    expect(within(flagged).getAllByText(IMG)).toHaveLength(2);
    expectNoInjectedElements();
  });

  it("shows a looked-up patient name containing markup as text in the booking flow", async () => {
    stubFetch((call: StubbedCall) => {
      if (call.url === "/api/v1/clinic/today") return jsonResponse(200, { date: "2030-01-09", timezone: "Asia/Kolkata" });
      if (call.url.startsWith("/api/v1/doctors")) return jsonResponse(200, { items: [] });
      if (call.url === "/api/v1/auth/me") return jsonResponse(200, sessionBody());
      if (call.url === "/api/v1/patients/lookup") {
        return jsonResponse(200, { items: [{ id: "p-1", full_name: IMG, phone: SCRIPT }] });
      }
      throw new Error(`unexpected ${call.method} ${call.url}`);
    });
    renderWithProviders(<BookingFlow />);

    fireEvent.change(screen.getByLabelText("Patient's phone number"), { target: { value: "+91 90000 00000" } });
    fireEvent.click(screen.getByRole("button", { name: "Find patient" }));

    const match = await screen.findByRole("radio", { name: (name) => name.includes(IMG) });
    const label = match.closest("label");
    expect(label).not.toBeNull();
    if (!label) return;
    expect(within(label).getByText(IMG).textContent).toBe(IMG);
    expect(within(label).getByText(SCRIPT).textContent).toBe(SCRIPT);
    expectNoInjectedElements();
  });

  it("shows assistant tool arguments and results containing markup as text in the activity log", async () => {
    const args = { full_name: IMG, reason: SCRIPT };
    stubFetch((call: StubbedCall) => {
      if (call.url.startsWith("/api/v1/audit")) {
        return jsonResponse(
          200,
          page([
            {
              id: 1,
              ts: "2030-01-09T04:00:00Z",
              actor_type: "agent",
              actor_id: IMG,
              patient_id: "p-1",
              action: SCRIPT,
              args,
              result: IMG,
              latency_ms: 12,
              request_id: "req-ac3",
            },
          ]),
        );
      }
      throw new Error(`unexpected ${call.method} ${call.url}`);
    });
    renderWithProviders(<AuditLog />);

    const cell = await screen.findByRole("cell", { name: SCRIPT });
    const row = cell.closest("tr");
    expect(row).not.toBeNull();
    if (!row) return;
    expect(within(row).getByText("Telegram assistant")).toBeTruthy();
    expect(within(row).getAllByText(IMG)).toHaveLength(2);
    expect(row.querySelector("pre")?.textContent).toBe(JSON.stringify(args, null, 2));
    expectNoInjectedElements();
  });

  it("shows a staff-written clinic answer containing markup as text", async () => {
    const answer = `Parking is free. ${IMG} ${SCRIPT}`;
    stubFetch((call: StubbedCall) => {
      if (call.url.startsWith("/api/v1/faq")) {
        return jsonResponse(
          200,
          page([{ id: "f-1", topic: IMG, aliases: [SCRIPT], answer, updated_at: "2030-01-09T04:00:00Z" }]),
        );
      }
      throw new Error(`unexpected ${call.method} ${call.url}`);
    });
    renderWithProviders(<FaqEditor />);

    expect((await screen.findByRole("heading", { name: IMG })).textContent).toBe(IMG);
    expect(screen.getByText(`Also matches: ${SCRIPT}`)).toBeTruthy();
    expect(screen.getByText(answer).textContent).toBe(answer);
    expectNoInjectedElements();
  });
});
