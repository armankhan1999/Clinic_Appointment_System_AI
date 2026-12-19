import type { Locale } from "@slotsense/i18n/locales";
import { problemMessage, type Messages } from "@slotsense/i18n/messages";
import { BrandWordmark } from "@slotsense/ui/brand-mark";
import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { CloudOff, RefreshCw, SearchX } from "lucide-react";

import { Notice } from "@/components/notice";
import { Shell } from "@/components/shell";

interface PageProps {
  locale: Locale;
  messages: Messages;
}

/** For every host that has no hospital to show. It does not say which hosts those are (P8-S02-AC3). */
export function UnknownSitePage({ locale, messages }: PageProps) {
  const { title, body } = messages.patient.unknownSite;
  return (
    <Shell locale={locale} messages={messages} title={<BrandWordmark />}>
      <Notice icon={<SearchX />} title={title}>
        <p className="text-muted-foreground">{body}</p>
      </Notice>
    </Shell>
  );
}

/** While the API gives no usable answer: we do not know the hospital, so there is no number to show. */
export function UnavailablePage({ locale, messages, code, reference }: PageProps & { code: string; reference: string }) {
  const { title, urgent, retry, reference: referenceLabel } = messages.patient.unavailable;
  return (
    <Shell locale={locale} messages={messages} title={<BrandWordmark />}>
      <Notice icon={<CloudOff />} title={title}>
        <p>{problemMessage(messages, code)}</p>
        <p className="text-muted-foreground">{urgent}</p>
        {/* An empty address is this page again: it needs no JavaScript. */}
        <a href="" className={cn(buttonVariants({ size: "lg" }), "h-auto min-h-12 shrink whitespace-normal")}>
          <RefreshCw aria-hidden />
          {retry}
        </a>
        <p className="text-body-sm text-muted-foreground">
          {referenceLabel}: <span className="tabular">{reference}</span>
        </p>
      </Notice>
    </Shell>
  );
}
