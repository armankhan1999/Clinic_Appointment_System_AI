import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { Clock, MapPin, Phone } from "lucide-react";

import { HomeFrame } from "@/components/home-frame";
import { hospitalContext } from "@/lib/page-context";
import { languageOf, telephoneUri } from "@/lib/text";

export default async function HomePage() {
  const { tenant, messages } = await hospitalContext();
  const { home } = messages.patient;
  return (
    <HomeFrame
      sign={
        <h1
          lang={languageOf(tenant.name)}
          className="text-[clamp(2rem,1.5rem+2.5vw,3.25rem)] leading-tight font-medium text-balance"
        >
          {tenant.name}
        </h1>
      }
      counter={
        tenant.phone === "" ? (
          <p>{home.noPhone}</p>
        ) : (
          <section aria-labelledby="counter" className="space-y-5">
            <h2 id="counter" className="text-title font-medium text-balance">
              {home.intro}
            </h2>
            <CallButton phone={tenant.phone} label={home.call} />
            {tenant.front_desk_hours !== "" && (
              <Detail icon={<Clock />} term={home.hours}>
                {tenant.front_desk_hours}
              </Detail>
            )}
            <p className="border-t pt-4 text-body-sm text-muted-foreground">{home.ready}</p>
          </section>
        )
      }
      details={
        tenant.address !== "" && (
          <Detail icon={<MapPin />} term={home.address}>
            {tenant.address}
          </Detail>
        )
      }
    />
  );
}

/** The one thing a patient can do here today, so it is the largest thing on the page. */
function CallButton({ phone, label }: { phone: string; label: string }) {
  const uri = telephoneUri(phone);
  const content = (
    <>
      <Phone aria-hidden className="size-6 shrink-0" />
      <span className="flex min-w-0 flex-col">
        <span className="text-body-sm font-normal opacity-85">{label}</span>
        <span className="tabular text-slot">{phone}</span>
      </span>
    </>
  );
  const layout = "h-auto min-h-18 w-full justify-start gap-4 rounded-lg px-[20px] py-3 text-left whitespace-normal";
  // Without a number we can dial, the same block as plain text.
  if (uri === null) return <p className={cn("flex items-center bg-muted font-medium", layout)}>{content}</p>;
  return (
    <a href={uri} className={cn(buttonVariants(), layout)}>
      {content}
    </a>
  );
}

function Detail({ icon, term, children }: { icon: React.ReactNode; term: string; children: string }) {
  return (
    <dl className="relative pl-9">
      <dt className="text-body-sm text-muted-foreground [&_svg]:absolute [&_svg]:top-0.5 [&_svg]:left-0 [&_svg]:size-5 [&_svg]:text-violet">
        {icon}
        {term}
      </dt>
      <dd lang={languageOf(children)} className="mt-0.5 font-medium text-balance whitespace-pre-line">
        {children}
      </dd>
    </dl>
  );
}
