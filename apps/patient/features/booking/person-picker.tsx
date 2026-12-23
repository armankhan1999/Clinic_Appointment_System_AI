import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { UserPlus } from "lucide-react";

/** One person a booking can be for, named `Rohan Verma (child, 03 Jul 2015)` (E06-S03-AC1). */
export interface PickerPerson {
  personId: string;
  label: string;
}

interface PersonPickerProps {
  people: PickerPerson[];
  texts: Messages["patient"]["book"];
  /** The family page, where `Someone new` is added; null when the hospital's limit leaves no room. */
  addHref: string | null;
  chosen?: string;
  /** The doctor chosen before the person, from a doctor's page: kept through the choice. */
  doctor?: string;
}

/**
 * "Who is this visit for?" as a plain form: a radio list and a submit that reloads /book with the choice, so it works
 * without JavaScript. The choice is only a person id; the API binds it to the signed-in number (E06-S03-AC5).
 */
export function PersonPicker({ people, texts, addHref, chosen, doctor }: PersonPickerProps) {
  return (
    <form method="get" className="space-y-5">
      {doctor !== undefined && <input type="hidden" name="doctor" value={doctor} />}
      <fieldset className="space-y-3">
        <legend className="mb-3 text-title font-medium">{texts.who}</legend>
        {people.map(({ personId, label }, index) => (
          <label
            key={personId}
            className="flex min-h-14 cursor-pointer items-center gap-3 rounded-lg border bg-card px-4 py-3 has-[:checked]:border-primary has-[:checked]:bg-primary-soft has-[:focus-visible]:ring-4 has-[:focus-visible]:ring-ring/25"
          >
            <input
              type="radio"
              name="for"
              value={personId}
              required
              defaultChecked={chosen === personId || (chosen === undefined && index === 0 && people.length === 1)}
              className="size-5 shrink-0 accent-primary"
            />
            <span className="font-medium">{label}</span>
          </label>
        ))}
      </fieldset>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <button type="submit" className={cn(buttonVariants({ size: "lg" }), "h-auto min-h-12 whitespace-normal")}>
          {texts.continue}
        </button>
        {addHref && (
          <a href={addHref} className="inline-flex min-h-11 items-center gap-2 font-medium text-link underline underline-offset-4">
            <UserPlus aria-hidden className="size-5" />
            {texts.someoneNew}
          </a>
        )}
      </div>
    </form>
  );
}
