"use client";

import { createContext, useContext } from "react";

interface CrashText {
  title: string;
  body: string;
  retry: string;
}

const CrashTextContext = createContext<CrashText | null>(null);

/** Gives the error pages their text: they are client components and must not bring a catalogue to the browser. */
export const CrashTextProvider = CrashTextContext.Provider;

/** Shown in place of a page that failed. The header and the hospital's phone number stay on the screen. */
export function Crash({ retry }: { error: unknown; retry: () => void }) {
  const text = useContext(CrashTextContext);
  if (text === null) throw new Error("Crash needs a CrashTextProvider above it");
  return (
    <div role="alert" className="mx-auto flex max-w-xl flex-col items-start gap-4 px-5 py-12 md:py-20">
      <h1 className="text-display font-medium text-balance">{text.title}</h1>
      <p className="text-muted-foreground">{text.body}</p>
      <button
        type="button"
        onClick={() => retry()}
        className="inline-flex h-12 items-center rounded-md bg-primary px-5 font-medium text-primary-foreground"
      >
        {text.retry}
      </button>
    </div>
  );
}
