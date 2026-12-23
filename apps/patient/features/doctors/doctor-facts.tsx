import type { Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { CalendarClock, IndianRupee, Languages, MapPin, ShieldCheck } from "lucide-react";

import { feeText, languageName, slotText, type Doctor } from "@/features/doctors/doctors";

type Texts = Messages["patient"]["doctors"];

/** The facts a patient chooses by (E09-S03-AC1), each with its label in words: never an icon or colour alone. */
export function DoctorFacts({ doctor, locale, texts }: { doctor: Doctor; locale: Locale; texts: Texts }) {
  const slot = doctor.next_slot;
  return (
    <dl className="grid gap-3 text-body-sm sm:grid-cols-2">
      <Fact icon={<CalendarClock />} term={texts.nextFree}>
        {slot === null ? texts.noSlot : `${slotText(slot.start, slot.time_zone, locale)}, ${slot.branch_name}`}
      </Fact>
      {doctor.fee_paise !== null && (
        <Fact icon={<IndianRupee />} term={texts.fee}>
          <span className="tabular">{feeText(doctor.fee_paise, locale)}</span>
        </Fact>
      )}
      {doctor.qualifications !== null && <Fact term={texts.qualifications}>{doctor.qualifications}</Fact>}
      {doctor.registration_number !== null && (
        <Fact icon={<ShieldCheck />} term={texts.registration}>
          <span className="tabular">{doctor.registration_number}</span>
          {doctor.registration_council !== null && <span className="text-muted-foreground">, {doctor.registration_council}</span>}
          {doctor.registration_checked && <span className="block font-medium">{texts.checked}</span>}
        </Fact>
      )}
      {doctor.languages !== null && doctor.languages.length > 0 && (
        <Fact icon={<Languages />} term={texts.languages}>
          {doctor.languages.map((tag) => languageName(tag, locale)).join(", ")}
        </Fact>
      )}
      <Fact icon={<MapPin />} term={texts.branches}>
        {doctor.branches.map((branch) => (branch.city === null ? branch.name : `${branch.name}, ${branch.city}`)).join("; ")}
        {doctor.distance_km !== null && doctor.distance_km > 0 && (
          <span className="block text-muted-foreground">
            <span className="tabular">{doctor.distance_km.toLocaleString(`${locale}-IN`)}</span> {texts.kmAway}
          </span>
        )}
      </Fact>
    </dl>
  );
}

/** A term and its value in a group of a description list: a group may hold only dt and dd. */
function Fact({ term, icon, children }: { term: string; icon?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="flex items-center gap-2 text-muted-foreground">
        <span aria-hidden className="size-5 shrink-0 [&_svg]:size-5">
          {icon}
        </span>
        {term}
      </dt>
      <dd className="break-words pl-7">{children}</dd>
    </div>
  );
}
