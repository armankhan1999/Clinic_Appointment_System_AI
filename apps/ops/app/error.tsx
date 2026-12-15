"use client";

import { Button } from "@slotsense/ui/button";
import { CircleAlert, RefreshCw } from "lucide-react";

export default function RouteError({ retry }: { error: unknown; retry: () => void }) {
  return (
    <div role="alert" className="mx-auto flex max-w-xl flex-col items-start gap-4 p-8">
      <CircleAlert aria-hidden className="size-8 text-destructive" />
      <div className="space-y-1">
        <h1 className="font-heading text-heading font-medium">This screen hit a problem</h1>
        <p className="text-muted-foreground">Try again. If it keeps happening, reload the page.</p>
      </div>
      <Button onClick={() => retry()}>
        <RefreshCw aria-hidden />
        Try again
      </Button>
    </div>
  );
}
