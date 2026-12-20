import type { Metadata } from "next";

import { AcceptInvitation } from "@/features/auth/accept-invitation";
import { SignInFrame } from "@/features/auth/sign-in-frame";

export const metadata: Metadata = { title: "Set your password" };

export default function AcceptInvitationPage() {
  return (
    <SignInFrame
      title="Welcome to SlotSense AI"
      description="Choose a password to open your staff account."
      footer="Each sign-in asks for this password and a code that we send to your email."
    >
      <AcceptInvitation />
    </SignInFrame>
  );
}
