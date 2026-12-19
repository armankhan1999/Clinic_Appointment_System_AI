import { Skeleton } from "@slotsense/ui/skeleton";

import { HomeFrame } from "@/components/home-frame";
import { pageContext } from "@/lib/page-context";

/** Shown while the home page is on its way from another page of the site. */
export default async function HomeLoading() {
  const { messages } = await pageContext();
  return (
    <div role="status">
      <span className="sr-only">{messages.patient.shell.loading}</span>
      <HomeFrame
        sign={<Skeleton className="h-10 w-3/4 bg-white/15 lg:h-14" />}
        counter={
          <div className="space-y-5">
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-18 w-full rounded-lg" />
            <Skeleton className="h-11 w-2/3" />
          </div>
        }
        details={<Skeleton className="h-11 w-2/3" />}
      />
    </div>
  );
}
