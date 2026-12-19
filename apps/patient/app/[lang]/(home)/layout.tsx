import { HospitalShell } from "@/components/shell";
import { hospitalContext } from "@/lib/page-context";

export default async function HomeLayout({ children }: { children: React.ReactNode }) {
  return (
    <HospitalShell {...await hospitalContext()} home>
      {children}
    </HospitalShell>
  );
}
