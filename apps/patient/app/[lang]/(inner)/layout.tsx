import { HospitalShell } from "@/components/shell";
import { hospitalContext } from "@/lib/page-context";

/** Every page but the home page: the header names the hospital and leads home. */
export default async function InnerLayout({ children }: { children: React.ReactNode }) {
  return <HospitalShell {...await hospitalContext()}>{children}</HospitalShell>;
}
