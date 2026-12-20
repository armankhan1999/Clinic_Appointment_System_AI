import type { Metadata } from "next";
import { Suspense } from "react";

import { LoginForm } from "@/features/auth/login-form";
import { SignInFrame } from "@/features/auth/sign-in-frame";
import { Skeleton } from "@slotsense/ui/skeleton";

export const metadata: Metadata = { title: "Sign in" };

export default function LoginPage() {
  return (
    <SignInFrame
      title="Sign in to SlotSense AI"
      description="Use your work email, or the staff account your admin gave you."
      footer="Forgot your password or locked out? Ask the clinic admin to unlock your account."
    >
      <Suspense fallback={<Skeleton className="h-64 w-full" />}>
        <LoginForm />
      </Suspense>
    </SignInFrame>
  );
}
