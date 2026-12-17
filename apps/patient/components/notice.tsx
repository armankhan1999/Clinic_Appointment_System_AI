/** The place and width of a page that has one thing to say, in line with the header above it. */
export const NOTICE_FRAME = "mx-auto w-full max-w-5xl px-side py-12 md:px-8 md:py-20 [&>*]:max-w-xl";

/** A page that has one thing to say: what happened, and what the person can do about it. */
export function Notice({ title, icon, children }: { title: string; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className={NOTICE_FRAME}>
      <div className="flex flex-col items-start gap-4">
        <div aria-hidden className="grid size-12 place-items-center rounded-xl bg-primary-soft text-primary-soft-foreground [&_svg]:size-6">
          {icon}
        </div>
        <h1 className="text-display font-medium text-balance">{title}</h1>
        {children}
      </div>
    </div>
  );
}
