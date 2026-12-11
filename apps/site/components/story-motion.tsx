"use client";

import { useGSAP } from "@gsap/react";
import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import { SplitText } from "gsap/SplitText";
import Lenis from "lenis";
import { useEffect, useRef, type ReactNode } from "react";

import { chapterKeyDirection, chapterStep, clockForChapter } from "@/lib/story";

gsap.registerPlugin(ScrollTrigger, SplitText, useGSAP);

const MOTION = "(prefers-reduced-motion: no-preference)";
// Scenes pin only when the copy and the illustration sit side by side.
const WIDE = "(min-width: 1024px)";
const FINE_POINTER = "(pointer: fine)";
const MAGNET_MAX_PX = 6;

/*
 * All motion for the homepage, attached to server-rendered markup through data attributes.
 * The HTML is already in its final state; animations only add "from" states inside a
 * prefers-reduced-motion: no-preference media query, so reduced motion and no-JS show the full page.
 */
export function StoryMotion({ children }: { children: ReactNode }) {
  const root = useRef<HTMLDivElement>(null);
  const lenisRef = useRef<Lenis | null>(null);
  const activeRef = useRef(0);

  useGSAP(
    () => {
      const el = root.current;
      if (!el) return;
      ScrollTrigger.config({ ignoreMobileResize: true });

      const mm = gsap.matchMedia();
      mm.add({ motion: MOTION, wide: WIDE, fine: FINE_POINTER }, (context) => {
        const { motion, wide, fine } = context.conditions as { motion: boolean; wide: boolean; fine: boolean };
        if (!motion) return;

        const lenis = new Lenis({ autoRaf: false, anchors: true, lerp: 0.1 });
        lenisRef.current = lenis;
        lenis.on("scroll", ScrollTrigger.update);
        const tick = (time: number) => lenis.raf(time * 1000);
        gsap.ticker.add(tick);
        gsap.ticker.lagSmoothing(0);

        revealHeadings(el);
        revealBlocks(el);
        bookingScene(el, wide);
        changesScene(el);
        cardScenes(el);
        const removeTilt = deskScene(el, fine);
        const removeMagnets = fine ? magnets(el) : () => {};

        return () => {
          removeMagnets();
          removeTilt();
          gsap.ticker.remove(tick);
          gsap.ticker.lagSmoothing(500, 33);
          lenis.destroy();
          lenisRef.current = null;
        };
      });

      dayRail(el, activeRef);
      const refresh = () => ScrollTrigger.refresh();
      void document.fonts?.ready.then(refresh);
    },
    { scope: root },
  );

  useEffect(() => {
    const el = root.current;
    if (!el) return;
    const chapters = Array.from(el.querySelectorAll<HTMLElement>("[data-chapter]"));
    const timers = new Set<number>();

    const press = (key: "j" | "k") => {
      const cap = el.querySelector<HTMLElement>(`[data-keycap="${key}"]`);
      if (!cap) return;
      cap.dataset.pressed = "true";
      const timer = window.setTimeout(() => {
        cap.dataset.pressed = "false";
        timers.delete(timer);
      }, 160);
      timers.add(timer);
    };

    const onKeyDown = (event: KeyboardEvent) => {
      const direction = chapterKeyDirection(event);
      if (direction === null || chapters.length === 0) return;
      event.preventDefault();
      press(direction === 1 ? "j" : "k");
      const target = chapters[chapterStep(activeRef.current, direction, chapters.length)];
      const lenis = lenisRef.current;
      if (lenis) {
        lenis.scrollTo(target, { duration: 1.1 });
      } else {
        target.scrollIntoView({ block: "start" });
      }
      target.focus({ preventScroll: true });
    };

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      timers.forEach((timer) => window.clearTimeout(timer));
    };
  }, []);

  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.pointerType !== "mouse") return;
    const card = (event.target as HTMLElement).closest<HTMLElement>("[data-spotlight]");
    if (!card) return;
    const rect = card.getBoundingClientRect();
    card.style.setProperty("--mx", `${event.clientX - rect.left}px`);
    card.style.setProperty("--my", `${event.clientY - rect.top}px`);
  };

  return (
    <div ref={root} onPointerMove={onPointerMove}>
      {children}
    </div>
  );
}

/** Clock and active chapter on the rail. Runs with and without motion: it is information, not decoration. */
function dayRail(el: HTMLElement, activeRef: { current: number }) {
  const rail = el.querySelector<HTMLElement>("[data-rail]");
  const clock = el.querySelector<HTMLElement>("[data-rail-clock]");
  const links = Array.from(el.querySelectorAll<HTMLElement>("[data-rail-link]"));
  const chapters = gsap.utils.toArray<HTMLElement>("[data-chapter]", el);
  const setActive = (index: number) => {
    activeRef.current = index;
    if (rail) rail.dataset.tone = chapters[index]?.dataset.tone ?? "light";
    links.forEach((link, i) => {
      link.dataset.active = String(i === index);
      if (i === index) link.setAttribute("aria-current", "step");
      else link.removeAttribute("aria-current");
    });
  };
  setActive(0);
  chapters.forEach((chapter, index) => {
    // A chapter is "current" once it fills most of the screen...
    ScrollTrigger.create({
      trigger: chapter,
      start: index === 0 ? "top top" : "top 55%",
      end: "bottom 55%",
      onToggle: (self) => {
        if (self.isActive) setActive(index);
      },
    });
    // ...and its clock runs while it passes the reading line near the top, so it shows the chapter's own
    // hour while the heading is being read. The first chapter starts at the top so the page opens at 07:00.
    ScrollTrigger.create({
      trigger: chapter,
      start: index === 0 ? "top top" : "top 25%",
      end: "bottom 25%",
      onUpdate: (self) => {
        if (clock) clock.textContent = clockForChapter(index, self.progress);
      },
    });
  });
}

function revealHeadings(el: HTMLElement) {
  gsap.utils.toArray<HTMLElement>('[data-reveal="lines"]', el).forEach((heading) => {
    SplitText.create(heading, {
      type: "lines",
      mask: "lines",
      autoSplit: true,
      onSplit: (self) =>
        gsap.from(self.lines, {
          yPercent: 110,
          duration: 1.05,
          ease: "expo.out",
          stagger: 0.08,
          scrollTrigger: { trigger: heading, start: "top 85%", once: true },
        }),
    });
  });

  // The problem statement lights up word by word as it scrolls past.
  gsap.utils.toArray<HTMLElement>('[data-reveal="words"]', el).forEach((paragraph) => {
    SplitText.create(paragraph, {
      type: "words",
      aria: "none",
      onSplit: (self) =>
        gsap.fromTo(
          self.words,
          { opacity: 0.16 },
          {
            opacity: 1,
            ease: "none",
            stagger: 0.1,
            scrollTrigger: { trigger: paragraph, start: "top 80%", end: "bottom 45%", scrub: 0.6 },
          },
        ),
    });
  });
}

function revealBlocks(el: HTMLElement) {
  gsap.utils.toArray<HTMLElement>('[data-reveal="fade"]', el).forEach((block) => {
    gsap.from(block, {
      y: 24,
      autoAlpha: 0,
      duration: 0.9,
      ease: "power3.out",
      scrollTrigger: { trigger: block, start: "top 88%", once: true },
    });
  });
  gsap.utils.toArray<HTMLElement>('[data-reveal="stagger"]', el).forEach((list) => {
    gsap.from(list.children, {
      y: 28,
      autoAlpha: 0,
      duration: 0.9,
      ease: "power3.out",
      stagger: 0.07,
      scrollTrigger: { trigger: list, start: "top 85%", once: true },
    });
  });
}

/** 09:30: the chat plays out line by line and the chosen slot fills. Pinned and scrubbed on wide screens. */
function bookingScene(el: HTMLElement, wide: boolean) {
  const scene = el.querySelector<HTMLElement>('[data-scene="booking"]');
  if (!scene) return;
  const lines = Array.from(scene.querySelectorAll<HTMLElement>("[data-chat-line]"));
  const fill = scene.querySelector<HTMLElement>("[data-slot-fill]");
  if (lines.length < 4 || !fill) return;

  const timeline = gsap.timeline({
    defaults: { duration: 0.5, ease: "power2.out" },
    scrollTrigger: wide
      ? { trigger: scene, start: "center center", end: "+=110%", pin: true, scrub: 0.6, anticipatePin: 1 }
      : { trigger: scene, start: "top 70%", once: true },
  });
  timeline
    .from(lines[0], { y: 18, autoAlpha: 0 })
    .from(lines[1], { y: 18, autoAlpha: 0 }, "+=0.25")
    .from(lines[2], { y: 18, autoAlpha: 0 }, "+=0.25")
    .from(fill, { scale: 0.4, autoAlpha: 0, ease: "back.out(2)" }, "+=0.15")
    .from(lines[3], { y: 18, autoAlpha: 0 }, "+=0.1");
}

/** 11:00: the booking card travels from tomorrow 10:30 to Friday 16:00 as the section scrolls in. */
function changesScene(el: HTMLElement) {
  const scene = el.querySelector<HTMLElement>('[data-scene="changes"]');
  const card = scene?.querySelector<HTMLElement>("[data-move-card]");
  const from = scene?.querySelector<HTMLElement>("[data-move-from]");
  if (!scene || !card || !from) return;
  const freed = from.firstElementChild;

  const timeline = gsap.timeline({
    scrollTrigger: { trigger: scene, start: "top 80%", end: "top 35%", scrub: 0.6, invalidateOnRefresh: true },
  });
  timeline.from(card, {
    x: () => from.getBoundingClientRect().left - card.getBoundingClientRect().left,
    y: () => from.getBoundingClientRect().top - card.getBoundingClientRect().top,
    ease: "power2.inOut",
    duration: 1,
  });
  if (freed) timeline.from(freed, { autoAlpha: 0, duration: 0.3 }, ">-0.2");
}

/** 13:00 reminders and 15:00 attention items arrive one after another. */
function cardScenes(el: HTMLElement) {
  const reminders = el.querySelector<HTMLElement>('[data-scene="reminders"]');
  if (reminders) {
    gsap.from(reminders.querySelectorAll("[data-reminder]"), {
      y: 48,
      rotate: -2,
      autoAlpha: 0,
      duration: 1,
      ease: "expo.out",
      stagger: 0.25,
      scrollTrigger: { trigger: reminders, start: "top 75%", once: true },
    });
  }
  const handoff = el.querySelector<HTMLElement>('[data-scene="handoff"]');
  if (handoff) {
    const timeline = gsap.timeline({ scrollTrigger: { trigger: handoff, start: "top 75%", once: true } });
    timeline
      .from(handoff.querySelectorAll("[data-attention-item]"), {
        x: 32,
        autoAlpha: 0,
        duration: 0.8,
        ease: "power3.out",
        stagger: 0.14,
      })
      .from(handoff.querySelectorAll("[data-alert-edge]"), { scaleY: 0, duration: 0.6, ease: "power2.out" }, 0.3);
  }
}

/** 17:00: the dashboard drawing rises into place; with a mouse it leans slightly towards the pointer. */
function deskScene(el: HTMLElement, fine: boolean): () => void {
  const scene = el.querySelector<HTMLElement>('[data-scene="desk"]');
  const frame = scene?.querySelector<HTMLElement>("[data-tilt]");
  if (!scene || !frame) return () => {};
  gsap.fromTo(
    frame,
    { rotationX: 16, y: 90, scale: 0.94, transformOrigin: "50% 0%" },
    {
      rotationX: 0,
      y: 0,
      scale: 1,
      ease: "none",
      scrollTrigger: { trigger: scene, start: "top 95%", end: "top 35%", scrub: 0.6 },
    },
  );
  if (!fine) return () => {};
  const tiltTo = gsap.quickTo(frame, "rotationY", { duration: 0.6, ease: "power3.out" });
  const onMove = (event: PointerEvent) => {
    const rect = scene.getBoundingClientRect();
    tiltTo(((event.clientX - rect.left) / rect.width - 0.5) * 6);
  };
  const onLeave = () => tiltTo(0);
  scene.addEventListener("pointermove", onMove);
  scene.addEventListener("pointerleave", onLeave);
  return () => {
    scene.removeEventListener("pointermove", onMove);
    scene.removeEventListener("pointerleave", onLeave);
  };
}

/** Primary calls to action lean towards the mouse by at most 6 px. */
function magnets(el: HTMLElement): () => void {
  const removers = gsap.utils.toArray<HTMLElement>("[data-magnetic]", el).map((target) => {
    const xTo = gsap.quickTo(target, "x", { duration: 0.4, ease: "power3.out" });
    const yTo = gsap.quickTo(target, "y", { duration: 0.4, ease: "power3.out" });
    const clamp = gsap.utils.clamp(-MAGNET_MAX_PX, MAGNET_MAX_PX);
    const move = (event: PointerEvent) => {
      const rect = target.getBoundingClientRect();
      xTo(clamp((event.clientX - (rect.left + rect.width / 2)) * 0.25));
      yTo(clamp((event.clientY - (rect.top + rect.height / 2)) * 0.25));
    };
    const leave = () => {
      xTo(0);
      yTo(0);
    };
    target.addEventListener("pointermove", move);
    target.addEventListener("pointerleave", leave);
    return () => {
      target.removeEventListener("pointermove", move);
      target.removeEventListener("pointerleave", leave);
    };
  });
  return () => removers.forEach((remove) => remove());
}
