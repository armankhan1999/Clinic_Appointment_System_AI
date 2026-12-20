import { problemMessage, type Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { CloudOff, RefreshCw } from "lucide-react";

import { Notice } from "@/components/notice";

/** A signed-in page whose data the API did not give: what went wrong, a retry, and the reference support asks for. */
export function ReadFailed({ messages, code, reference }: { messages: Messages; code: string; reference: string }) {
  const { title, retry, reference: referenceLabel } = messages.patient.unavailable;
  return (
    <Notice icon={<CloudOff />} title={title}>
      <p>{problemMessage(messages, code)}</p>
      {/* An empty address is this page again: it needs no JavaScript. */}
      <a href="" className={cn(buttonVariants({ size: "lg" }), "h-auto min-h-12 shrink whitespace-normal")}>
        <RefreshCw aria-hidden />
        {retry}
      </a>
      <p className="text-body-sm text-muted-foreground">
        {referenceLabel}: <span className="tabular">{reference}</span>
      </p>
    </Notice>
  );
}
