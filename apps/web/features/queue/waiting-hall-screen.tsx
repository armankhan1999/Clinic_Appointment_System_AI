"use client";

import { BellRing, Stethoscope, WifiOff } from "lucide-react";
import { useEffect, useState, useSyncExternalStore } from "react";

import type { DisplayFeed } from "@/lib/api/displays";

import { WaitingHall, type HallState } from "./waiting-hall";

/*
 * The waiting-hall TV (E13-S04-T05; frontend LLD 12.5), outside the staff layout and without a session. Built
 * for a 1920x1080 screen read from across a hall: token text 48 px and up, white on navy (17:1, AC5), every
 * state in text and icon. Labels alternate between English and the regional language every 10 s; Hindi is the
 * one regional catalogue so far (packages/i18n LOCALES), so it is the alternate for every hospital for now.
 */

export const LANGUAGE_SWITCH_MS = 10_000;

const LABELS = {
  en: { room: "Room", calling: "Now calling", withDoctor: "With the doctor", called: "Called", none: "No one has been called yet" },
  hi: { room: "कक्ष", calling: "अभी बुलाया गया", withDoctor: "डॉक्टर के पास", called: "बुलाया गया", none: "अभी तक किसी को नहीं बुलाया गया" },
} as const;
type Language = keyof typeof LABELS;

const STARTING: HallState = { phase: "starting" };

function useHall(screenId: string): HallState {
  const [hall] = useState(() => new WaitingHall(screenId));
  useEffect(() => {
    hall.start();
    return () => hall.stop();
  }, [hall]);
  return useSyncExternalStore(hall.subscribe, hall.getState, () => STARTING);
}

function useTicker(ms: number, enabled = true): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!enabled) return;
    const timer = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(timer);
  }, [ms, enabled]);
  return now;
}

const timeOf = (ms: number) => new Date(ms).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function Frame({ title, children }: { title?: string; children: React.ReactNode }) {
  return (
    <main className="flex min-h-dvh flex-col bg-sidebar px-16 py-12 text-sidebar-primary">
      <header className="flex items-baseline justify-between gap-8 border-b border-sidebar-border pb-6">
        <p className="font-headline text-[40px] font-semibold leading-tight">{title ?? "Waiting hall"}</p>
        <p className="text-[24px] text-sidebar-foreground">SlotSense AI</p>
      </header>
      {children}
    </main>
  );
}

function Message({ icon: Icon, title, detail }: { icon?: typeof WifiOff; title: string; detail: string }) {
  return (
    <section className="flex flex-1 flex-col items-center justify-center gap-6 text-center" role="status">
      {Icon ? <Icon aria-hidden className="size-20 text-sidebar-ring" /> : null}
      <h1 className="font-headline text-[64px] font-semibold leading-tight">{title}</h1>
      <p className="max-w-[48ch] text-[32px] leading-snug text-sidebar-foreground">{detail}</p>
    </section>
  );
}

function CodeState({ code, expiresAt }: { code: string; expiresAt: number }) {
  const now = useTicker(1_000);
  const left = Math.max(0, Math.ceil((expiresAt - now) / 1_000));
  const minutes = Math.floor(left / 60);
  const seconds = String(left % 60).padStart(2, "0");
  return (
    <section className="flex flex-1 flex-col items-center justify-center gap-10 text-center" aria-labelledby="pair-title">
      <h1 id="pair-title" className="font-headline text-[56px] font-semibold leading-tight">
        Pair this screen
      </h1>
      <p
        className="tabular rounded-3xl bg-sidebar-accent px-16 py-8 font-headline text-[160px] font-semibold leading-none tracking-[0.12em]"
        aria-label={`Pairing code ${code.split("").join(" ")}`}
        data-testid="pairing-code"
      >
        {code.slice(0, 3)} {code.slice(3)}
      </p>
      <p className="max-w-[52ch] text-[32px] leading-snug text-sidebar-foreground">
        A branch admin types this code in Settings, Branches, Waiting-hall screens.
      </p>
      <p className="tabular text-[28px] text-sidebar-foreground" aria-live="off">
        New code in {minutes}:{seconds}
      </p>
    </section>
  );
}

function Calls({ feed, stale, lastUpdate, language }: { feed: DisplayFeed; stale: boolean; lastUpdate: number; language: Language }) {
  const text = LABELS[language];
  const [latest, ...earlier] = stale ? [] : feed.called;
  return (
    <>
      {stale ? (
        <div role="alert" className="mt-8 flex items-center gap-5 rounded-2xl border-2 border-status-attention-edge bg-status-attention-bg px-8 py-6 text-foreground">
          <WifiOff aria-hidden className="size-12 shrink-0 text-status-attention" />
          <p className="text-[36px] font-semibold leading-tight">
            Reconnecting. Last update {timeOf(lastUpdate)}. Please wait for your token to be called.
          </p>
        </div>
      ) : null}
      <section aria-labelledby="calling" className="mt-10 flex flex-1 flex-col gap-10" lang={language}>
        <h1 id="calling" className="sr-only">
          {LABELS.en.calling}
        </h1>
        {latest ? (
          <div className="flex items-center justify-between gap-12 rounded-3xl bg-sidebar-accent px-12 py-10" aria-live="polite">
            <div className="space-y-3">
              <p className="flex items-center gap-4 text-[40px] text-sidebar-foreground">
                <BellRing aria-hidden className="size-10 text-sidebar-ring" />
                {text.calling}
              </p>
              <p className="tabular font-headline text-[144px] font-semibold leading-none" data-testid="latest-token">
                {latest.label}
              </p>
            </div>
            {latest.room ? (
              <p className="text-right">
                <span className="block text-[48px] text-sidebar-foreground">{text.room}</span>
                <span className="tabular block font-headline text-[120px] font-semibold leading-none">{latest.room}</span>
              </p>
            ) : null}
          </div>
        ) : stale ? null : (
          <p className="text-[48px] text-sidebar-foreground">{text.none}</p>
        )}
        {earlier.length > 0 ? (
          <ol className="grid grid-cols-2 gap-x-12 gap-y-6" aria-label="Earlier calls">
            {earlier.slice(0, 8).map((call) => (
              <li key={call.label} className="flex items-baseline justify-between gap-8 border-b border-sidebar-border pb-4">
                <span className="tabular font-headline text-[72px] font-semibold leading-none">{call.label}</span>
                <span className="flex items-baseline gap-6 text-[48px]">
                  {call.room ? (
                    <span>
                      <span className="text-sidebar-foreground">{text.room} </span>
                      <span className="tabular font-semibold">{call.room}</span>
                    </span>
                  ) : null}
                  <span className="flex items-center gap-2 text-[32px] text-sidebar-foreground">
                    {call.status === "in_consultation" ? <Stethoscope aria-hidden className="size-8" /> : <BellRing aria-hidden className="size-8" />}
                    {call.status === "in_consultation" ? text.withDoctor : text.called}
                  </span>
                </span>
              </li>
            ))}
          </ol>
        ) : null}
      </section>
    </>
  );
}

export function WaitingHallScreen({ screenId }: { screenId: string }) {
  const state = useHall(screenId);
  const [language, setLanguage] = useState<Language>("en");
  const showing = state.phase === "showing";
  useEffect(() => {
    if (!showing) return;
    const timer = setInterval(() => setLanguage((now) => (now === "en" ? "hi" : "en")), LANGUAGE_SWITCH_MS);
    return () => clearInterval(timer);
  }, [showing]);

  switch (state.phase) {
    case "starting":
      return (
        <Frame>
          <Message title="Connecting" detail="This screen is getting ready." />
        </Frame>
      );
    case "code":
      return (
        <Frame>
          <CodeState code={state.code} expiresAt={state.expiresAt} />
        </Frame>
      );
    case "missing":
      return (
        <Frame>
          <Message
            title="This screen address is not in use"
            detail="It was removed, or another TV already uses it. A branch admin can create a screen and open its new address here."
          />
        </Frame>
      );
    case "unreachable":
      return (
        <Frame>
          <Message icon={WifiOff} title="Cannot reach SlotSense AI" detail={`Trying again at ${timeOf(state.retryAt)}. Check this TV's network if this stays.`} />
        </Frame>
      );
    case "showing":
      return (
        <Frame title={state.feed.name}>
          <Calls feed={state.feed} stale={state.stale} lastUpdate={state.lastUpdate} language={language} />
        </Frame>
      );
  }
}
