import { PhoneNumber } from "@/components/phone-number";
import { hospitalContext } from "@/lib/page-context";
import { languageOf } from "@/lib/text";

export default async function HomePage() {
  const { tenant, messages } = await hospitalContext();
  const { home } = messages.patient;
  return (
    <div className="mx-auto max-w-5xl space-y-4 px-5 py-8 md:px-8">
      <h1 lang={languageOf(tenant.name)} className="text-display font-medium wrap-anywhere">{tenant.name}</h1>
      {tenant.phone !== "" && (
        <p>
          {home.intro} <PhoneNumber phone={tenant.phone} />
        </p>
      )}
    </div>
  );
}
