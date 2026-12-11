import { Chapter, Eyebrow } from "@/components/chapter";

/* Figures and wording come from the Phase 2 BRD's evidence, each linked to its source. */
const EVIDENCE = [
  {
    figure: "58.3%",
    text: "of OPD patients in a 2026 Jharkhand study waited more than three hours in total.",
    source: "Cureus, 2026",
    href: "https://pmc.ncbi.nlm.nih.gov/articles/PMC13682416/",
  },
  {
    figure: "61% vs 19%",
    text: "of English and Mandarin callers got an appointment in a US secret-shopper study. Language decides access.",
    source: "JAMA Network Open study, reported by TechTarget",
    href: "https://www.techtarget.com/patientengagement/news/366588456/Low-language-access-limits-patient-appointment-scheduling",
  },
  {
    figure: "No reminder",
    text: "Forgetting and getting no reminder were the top reasons for missed appointments in an Indian hospital study.",
    source: "IJCMPH, 2026",
    href: "https://dx.doi.org/10.18203/2394-6040.ijcmph20262291",
  },
] as const;

export function Queue() {
  return (
    <Chapter id="queue" className="pt-24 pb-40 md:pt-28">
      <div className="container-story">
        <Eyebrow id="queue" />
        <h2 id="queue-title" className="sr-only">
          Why hospitals need a front desk that never closes
        </h2>
        <p
          data-reveal="words"
          className="mt-8 max-w-[54rem] font-heading text-[1.875rem] leading-[1.18] font-normal tracking-[-0.03em] sm:text-[2.5rem] lg:text-[3rem]"
        >
          Phones ring before the desk is staffed. Patients wait for hours, forget their visits, and give up when
          nobody answers in their language.
        </p>

        <ul data-reveal="stagger" className="mt-16 grid gap-4 md:grid-cols-3">
          {EVIDENCE.map((item) => (
            <li
              key={item.figure}
              data-spotlight
              className="flex flex-col rounded-[var(--radius-panel)] border border-navy/[0.08] bg-white/80 p-6 shadow-[var(--shadow-card)] backdrop-blur"
            >
              <p className="text-gradient-data font-heading text-[2.5rem] leading-none font-normal tracking-[-0.04em] tabular">
                {item.figure}
              </p>
              <p className="mt-4 flex-1 text-[0.9375rem] leading-relaxed">{item.text}</p>
              <a
                href={item.href}
                target="_blank"
                rel="noopener noreferrer"
                className="text-support mt-5 text-[0.8125rem] underline decoration-navy/25 underline-offset-4 transition-colors hover:decoration-navy"
              >
                Source: {item.source}
                <span className="sr-only"> (opens in a new tab)</span>
              </a>
            </li>
          ))}
        </ul>
      </div>
    </Chapter>
  );
}
