import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { SearchX } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

import { Notice } from "@/components/notice";
import { hospitalContext } from "@/lib/page-context";

export async function generateMetadata(): Promise<Metadata> {
  const { messages } = await hospitalContext();
  return { title: messages.patient.notFound.title, robots: { index: false } };
}

/** What proxy.ts shows, with status 404, at every address of a hospital's site that has no page. */
export default async function MissingPage() {
  const { locale, messages } = await hospitalContext();
  const { title, body, home } = messages.patient.notFound;
  return (
    <Notice icon={<SearchX />} title={title}>
      <p className="text-muted-foreground">{body}</p>
      <Link href={`/${locale}`} className={cn(buttonVariants({ size: "lg" }), "h-auto min-h-12 shrink whitespace-normal")}>
        {home}
      </Link>
    </Notice>
  );
}
