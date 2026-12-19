import { telephoneUri } from "@/lib/text";

/** The hospital's number as a link that calls it, or as text when it is not one number a phone can dial. */
export function PhoneNumber({ phone }: { phone: string }) {
  const uri = telephoneUri(phone);
  if (uri === null) return <span className="tabular font-medium">{phone}</span>;
  return (
    <a href={uri} className="tabular inline-flex min-h-11 items-center font-medium text-link underline underline-offset-4">
      {phone}
    </a>
  );
}
