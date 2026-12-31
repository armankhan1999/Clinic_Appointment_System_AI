import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LoginForm } from "@/components/sign-in/login-form";

import { jsonResponse, operatorSession, renderConsole, stubFetch } from "./helpers";

const replace = vi.fn();
let search = new URLSearchParams();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  useSearchParams: () => search,
}));

const codeSent = () => jsonResponse(200, { attempt_id: "attempt-1", expires_in_seconds: 600, resend_in_seconds: 30 });
const problem = (status: number, code: string, extra: Record<string, unknown> = {}) =>
  jsonResponse(status, { type: "about:blank", title: code, status, code, detail: "x", ...extra });

function enterPassword() {
  fireEvent.change(screen.getByLabelText("Work email"), { target: { value: " asha@slotsense.test " } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "a long operator password" } });
  fireEvent.click(screen.getByRole("button", { name: "Email me a code" }));
}

beforeEach(() => {
  replace.mockReset();
  search = new URLSearchParams();
});

describe("LoginForm (P3-S08-T03: password, then an email code)", () => {
  it("checks the fields before it asks the server", () => {
    const calls = stubFetch([]);
    renderConsole(<LoginForm />);
    fireEvent.click(screen.getByRole("button", { name: "Email me a code" }));

    expect(screen.getByText("Enter your work email")).toBeTruthy();
    expect(screen.getByText("Enter your password")).toBeTruthy();
    expect(document.activeElement?.id).toBe("email");
    expect(calls).toEqual([]);
  });

  it("signs in with the code and goes only to a path of this console", async () => {
    search = new URLSearchParams({ next: "//evil.example/tenants" });
    const calls = stubFetch([codeSent(), jsonResponse(200, operatorSession())]);
    renderConsole(<LoginForm />);
    enterPassword();

    expect(await screen.findByText("asha@slotsense.test")).toBeTruthy();
    expect(screen.getByRole("button", { name: /New code in \d+ s/ }).hasAttribute("disabled")).toBe(true);
    fireEvent.change(screen.getByLabelText("Code from the email"), { target: { value: "12 34 56" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    // Before a session exists there is no CSRF token to send.
    expect(calls).toEqual([
      { url: "/api/ops/v1/auth/login", method: "POST", csrf: null },
      { url: "/api/ops/v1/auth/login/verify", method: "POST", csrf: null },
    ]);
  });

  it("says a wrong password without saying which part was wrong, and clears the password", async () => {
    stubFetch([problem(401, "UNAUTHENTICATED")]);
    renderConsole(<LoginForm />);
    enterPassword();

    expect((await screen.findByRole("alert")).textContent).toContain("Email or password is incorrect");
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
  });

  it("names the tries left for a wrong code and starts again when the attempt has ended", async () => {
    stubFetch([codeSent(), problem(400, "OTP_INVALID", { attempts_left: 2 }), problem(400, "LOGIN_STATE_INVALID")]);
    renderConsole(<LoginForm />);
    enterPassword();
    await screen.findByLabelText("Code from the email");

    fireEvent.change(screen.getByLabelText("Code from the email"), { target: { value: "000000" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toContain("2 tries left");

    fireEvent.change(screen.getByLabelText("Code from the email"), { target: { value: "111111" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("That sign-in has ended")).toBeTruthy();
    expect(screen.getByLabelText("Password")).toBeTruthy();
    expect(replace).not.toHaveBeenCalled();
  });
});
