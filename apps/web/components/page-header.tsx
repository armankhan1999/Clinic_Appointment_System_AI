import type { ReactNode } from "react";

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="flex flex-col gap-4 pb-8 md:flex-row md:items-end md:justify-between">
      <div className="space-y-1.5">
        <h1 className="font-heading text-[1.875rem] leading-tight font-medium tracking-[-0.025em] text-foreground md:text-[2.125rem]">
          {title}
        </h1>
        {description ? <div className="text-muted-foreground">{description}</div> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}
