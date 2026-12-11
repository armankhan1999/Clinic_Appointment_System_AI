import Link from "next/link";

import { BrandMark } from "@/components/brand-mark";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <main className="grid min-h-dvh place-items-center px-4 py-12">
      <div className="flex max-w-md flex-col items-start gap-5">
        <BrandMark />
        <p className="font-heading text-[4.5rem] leading-none font-normal tracking-[-0.05em] text-violet tabular">404</p>
        <div className="space-y-2">
          <h1 className="font-heading text-[1.75rem] leading-tight font-medium tracking-[-0.025em]">
            This page doesn&apos;t exist
          </h1>
          <p className="text-muted-foreground">The link may be old or mistyped.</p>
        </div>
        <Button asChild>
          <Link href="/">Go to today&apos;s schedule</Link>
        </Button>
      </div>
    </main>
  );
}
