import type { Metadata } from "next";

export const metadata: Metadata = { title: "Operations console" };

export default function ConsoleHomePage() {
  return (
    <div className="max-w-xl space-y-3">
      <h1 className="font-heading text-[1.875rem] leading-tight font-medium tracking-[-0.025em]">
        No operations screens in this release
      </h1>
      <p className="text-muted-foreground">
        You are signed in. Screens for hospitals, access and service health appear here once they are released.
      </p>
    </div>
  );
}
