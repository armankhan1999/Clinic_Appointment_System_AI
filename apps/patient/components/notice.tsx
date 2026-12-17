/** A page that has one thing to say: what happened, and what the person can do about it. */
export function Notice({ title, icon, children }: { title: string; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="mx-auto flex max-w-xl flex-col items-start gap-4 px-5 py-12 md:py-20">
      <div aria-hidden className="grid size-12 place-items-center rounded-xl bg-primary-soft text-primary-soft-foreground [&_svg]:size-6">
        {icon}
      </div>
      <h1 className="text-display font-medium text-balance">{title}</h1>
      {children}
    </div>
  );
}
