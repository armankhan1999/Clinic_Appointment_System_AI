"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  Bot,
  Building2,
  CalendarDays,
  CalendarPlus,
  ChartColumn,
  ClipboardCheck,
  CreditCard,
  FileSearch,
  FileText,
  Inbox,
  KeyRound,
  Languages,
  ListOrdered,
  LoaderCircle,
  LogOut,
  Menu,
  MessageSquareText,
  MessagesSquare,
  Power,
  QrCode,
  ReceiptIndianRupee,
  ScrollText,
  Settings,
  ShieldCheck,
  ShieldPlus,
  Stethoscope,
  Undo2,
  UserCog,
  Users,
  UsersRound,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";

import { BrandMark, BrandWordmark } from "@slotsense/ui/brand-mark";
import { useToast } from "@/components/toaster";
import { Button } from "@slotsense/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@slotsense/ui/sheet";
import { logout } from "@/lib/api/endpoints";
import { switchHospital } from "@/lib/api/identity";
import { isApiError } from "@slotsense/api-client/errors";
import type { Session } from "@/lib/api/schemas";
import { FEATURES, hasFeature } from "@/lib/entitlements";
import { can, type PermissionCode } from "@/lib/permissions";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@slotsense/ui/select";
import { cn } from "@slotsense/ui/utils";

/**
 * `anyOf`: the permissions that open the page; `feature`: the plan switch it needs. An item outside the plan is
 * hidden (P2-S07-AC1), and the page itself, opened by its address, says "Not in your plan" (E05-S06-AC1). The
 * server checks every request again (P3-S05-AC5).
 */
type NavItem = { href: string; label: string; icon: LucideIcon; anyOf?: PermissionCode[]; feature?: string };

const DAILY: NavItem[] = [
  { href: "/", label: "Today", icon: CalendarDays, anyOf: ["appointments.read"] },
  { href: "/book", label: "Book appointment", icon: CalendarPlus, anyOf: ["appointments.book"] },
  {
    href: "/queue",
    label: "OPD check-in",
    icon: ListOrdered,
    anyOf: ["appointments.arrive", "queue.read"],
    feature: FEATURES.queue,
  },
  { href: "/patients", label: "Patients and families", icon: UsersRound, anyOf: ["patients.search"] },
  { href: "/inbox", label: "Inbox", icon: Inbox, anyOf: ["conversations.read"] },
  { href: "/payments", label: "Payments", icon: CreditCard, anyOf: ["payments.read"], feature: FEATURES.payments },
  { href: "/payments/counter", label: "Counter", icon: QrCode, anyOf: ["payments.counter"], feature: FEATURES.payments },
  {
    href: "/payments/refunds",
    label: "Refunds",
    icon: Undo2,
    anyOf: ["refunds.read", "refunds.request"],
    feature: FEATURES.payments,
  },
  {
    href: "/payments/reconciliation",
    label: "Reconciliation",
    icon: FileSearch,
    anyOf: ["reconciliation.manage"],
    feature: FEATURES.payments,
  },
  {
    href: "/insurance",
    label: "Cashless insurance",
    icon: ShieldPlus,
    anyOf: ["insurance.manage"],
    feature: FEATURES.insurance,
  },
  { href: "/knowledge/documents", label: "Knowledge documents", icon: BookOpen, anyOf: ["knowledge.read"] },
];

// The Phase 1 admin pages still check the admin role as well (AdminGate).
const ADMIN: NavItem[] = [
  { href: "/admin/doctors", label: "Doctors and hours", icon: Stethoscope, anyOf: ["doctors.manage"] },
  { href: "/admin/faq", label: "Clinic answers", icon: MessageSquareText, anyOf: ["answers.manage"] },
  { href: "/admin/metrics", label: "Weekly numbers", icon: ChartColumn, anyOf: ["analytics.read"] },
  { href: "/admin/audit", label: "Activity log", icon: ScrollText, anyOf: ["audit.read"] },
  { href: "/settings/organisation", label: "Branches and departments", icon: Building2, anyOf: ["organisation.read"] },
  { href: "/settings/staff", label: "Staff and roles", icon: UserCog, anyOf: ["staff.read"] },
  { href: "/settings/channels", label: "Messaging channels", icon: MessagesSquare, anyOf: ["channels.read"] },
  {
    href: "/settings/payments",
    label: "Payment settings",
    icon: ReceiptIndianRupee,
    anyOf: ["payments.gateways.manage", "payments.rules.read"],
    feature: FEATURES.payments,
  },
  {
    href: "/settings/insurance",
    label: "Insurance settings",
    icon: ShieldPlus,
    anyOf: ["payers.read"],
    feature: FEATURES.insurance,
  },
  { href: "/settings/general", label: "Assistant settings", icon: Bot, anyOf: ["assistant.settings.manage"] },
  { href: "/settings/answers", label: "Approved answers", icon: ClipboardCheck, anyOf: ["answers.manage"] },
  { href: "/settings/translations", label: "Assistant texts", icon: Languages, anyOf: ["tenant.texts.read"] },
  { href: "/settings/ai", label: "AI switch and usage", icon: Power, anyOf: ["assistant.settings.manage", "assistant.usage.read"] },
  { href: "/compliance/rights", label: "Data rights requests", icon: FileText, anyOf: ["rights_requests.manage"] },
  {
    href: "/settings/privacy",
    label: "Privacy settings",
    icon: ShieldCheck,
    anyOf: ["privacy_contacts.manage", "retention.manage", "consent_notices.manage"],
  },
  { href: "/admin/staff", label: "Staff accounts", icon: Users, anyOf: ["staff.manage"] },
  { href: "/admin/settings", label: "Clinic settings", icon: Settings, anyOf: ["settings.read"] },
];

const ACCOUNT: NavItem[] = [{ href: "/account/sessions", label: "Where you're signed in", icon: KeyRound }];

// The two Phase 1 roles keep the names staff know; other roles read as their code until the session names them.
const ROLE_LABEL: Record<string, string> = { front_desk_executive: "Receptionist", branch_admin: "Clinic admin" };

function roleLabel(session: Session): string {
  const codes = [...new Set(session.scopes.map((scope) => scope.role))];
  if (codes.length === 0) return session.user.role === "admin" ? "Clinic admin" : "Receptionist";
  if (codes.length > 1) return `${codes.length} roles`;
  const code = codes[0];
  return ROLE_LABEL[code] ?? code.replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase());
}

function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

function NavLinks({ session, onNavigate }: { session: Session; onNavigate?: () => void }) {
  const pathname = usePathname();
  const renderItem = (item: NavItem) => {
    const active = isActive(pathname, item.href);
    return (
      <li key={item.href}>
        <Link
          href={item.href}
          onClick={onNavigate}
          aria-current={active ? "page" : undefined}
          className={cn(
            "group relative flex min-h-11 items-center gap-3 rounded-[10px] px-3 py-2 text-body-sm font-medium transition-colors duration-150 focus-visible:outline-sidebar-ring",
            active
              ? "bg-sidebar-accent text-sidebar-accent-foreground shadow-[inset_0_1px_0_rgb(255_255_255/0.06)]"
              : "text-sidebar-foreground hover:bg-white/[0.06] hover:text-white",
          )}
        >
          {active ? (
            <span aria-hidden className="absolute inset-y-2 left-0 w-[3px] rounded-full bg-[image:var(--gradient-brand-edge)]" />
          ) : null}
          <item.icon
            aria-hidden
            className={cn("size-[1.15rem] shrink-0", active ? "text-lavender" : "text-sidebar-muted group-hover:text-sidebar-foreground")}
          />
          {item.label}
        </Link>
      </li>
    );
  };

  const allowed = (items: NavItem[]) =>
    items.filter(
      (item) => (!item.anyOf || can(session, ...item.anyOf)) && (!item.feature || hasFeature(session, item.feature)),
    );
  const sections = [
    { id: "daily", title: "Daily work", items: allowed(DAILY) },
    { id: "admin", title: "Clinic admin", items: allowed(ADMIN) },
    { id: "account", title: "Your account", items: ACCOUNT },
  ].filter((section) => section.items.length > 0);

  return (
    <nav aria-label="Main" className="flex flex-col gap-7">
      {sections.map((section) => (
        <div key={section.id} className="flex flex-col gap-2">
          <p id={`${section.id}-nav-heading`} className="px-3 text-caption font-medium text-sidebar-muted">
            {section.title}
          </p>
          <ul aria-labelledby={`${section.id}-nav-heading`} className="flex flex-col gap-0.5">
            {section.items.map(renderItem)}
          </ul>
        </div>
      ))}
    </nav>
  );
}

/** The hospital this session works in; someone who works at several switches here (P2-S02-AC4). */
function Hospital({ session }: { session: Session }) {
  const notify = useToast();
  const switching = useMutation({
    mutationFn: switchHospital,
    // Nothing of the last hospital may stay on screen or in the cache, so the page loads anew.
    onSuccess: () => window.location.replace("/"),
    onError: (error) =>
      notify({
        tone: "error",
        title: "Couldn't switch hospital",
        description: "You are still working in this one. Try again.",
        requestId: isApiError(error) ? error.requestId : null,
      }),
  });
  if (session.tenants.length < 2) {
    return (
      <p className="flex items-center gap-2 px-3 text-body-sm text-sidebar-foreground">
        <Building2 aria-hidden className="size-4 shrink-0 text-sidebar-muted" />
        <span className="truncate">{session.tenant.name}</span>
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-1.5 px-1">
      <span id="hospital-label" className="px-2 text-caption font-medium text-sidebar-muted">
        Hospital
      </span>
      <Select
        value={session.tenant.id}
        disabled={switching.isPending}
        onValueChange={(tenantId) => (tenantId === session.tenant.id ? undefined : switching.mutate(tenantId))}
      >
        <SelectTrigger
          aria-labelledby="hospital-label"
          className="w-full border-white/15 bg-white/[0.06] text-white focus-visible:outline-sidebar-ring"
        >
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {session.tenants.map((tenant) => (
            <SelectItem key={tenant.id} value={tenant.id}>
              {tenant.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

function SignOut({ session }: { session: Session }) {
  const user = session.user;
  const queryClient = useQueryClient();
  const notify = useToast();
  const mutation = useMutation({
    mutationFn: logout,
    onSettled: (_data, error) => {
      // 401 means the session had already ended, which is what signing out wants anyway.
      if (error && !(isApiError(error) && error.status === 401)) {
        notify({
          tone: "error",
          title: "Couldn't sign out",
          description: "Check the connection and try again.",
          requestId: isApiError(error) ? error.requestId : null,
        });
        return;
      }
      queryClient.clear();
      window.location.replace("/login");
    },
  });

  return (
    <div className="flex flex-col gap-2 border-t border-sidebar-border pt-4">
      <div className="flex items-center gap-3 px-3">
        <span
          aria-hidden
          className="grid size-9 shrink-0 place-items-center rounded-full bg-white/10 font-heading text-body-sm font-medium text-white ring-1 ring-white/15"
        >
          {initials(user.display_name)}
        </span>
        <div className="min-w-0">
          <p className="truncate font-medium text-white">{user.display_name}</p>
          <p className="text-caption text-sidebar-muted">{roleLabel(session)}</p>
        </div>
      </div>
      <Button
        variant="ghost"
        className="justify-start text-sidebar-foreground hover:bg-white/[0.06] hover:text-white focus-visible:outline-sidebar-ring"
        disabled={mutation.isPending}
        onClick={() => mutation.mutate()}
      >
        {mutation.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <LogOut aria-hidden />}
        Sign out
      </Button>
    </div>
  );
}

function Brand() {
  return (
    <Link
      href="/"
      aria-label="SlotSense AI, go to Today"
      className="flex items-center gap-3 rounded-[10px] px-2 py-1 focus-visible:outline-sidebar-ring"
    >
      <BrandMark />
      <BrandWordmark />
    </Link>
  );
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const letters = parts.length > 1 ? `${parts[0][0]}${parts[parts.length - 1][0]}` : (parts[0] ?? "?").slice(0, 2);
  return letters.toUpperCase();
}

export function AppShell({ session, children }: { session: Session; children: ReactNode }) {
  const [menuOpen, setMenuOpen] = useState(false);
  const pathname = usePathname();

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[16.5rem_1fr]">
      <a
        href="#main"
        className="sr-only z-50 rounded-md bg-card px-4 py-2 focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Skip to content
      </a>

      <aside className="hidden bg-sidebar bg-[image:var(--sidebar-glow)] text-sidebar-foreground lg:sticky lg:top-0 lg:flex lg:h-dvh lg:flex-col lg:justify-between lg:gap-6 lg:overflow-y-auto lg:px-4 lg:py-5">
        <div className="flex flex-col gap-8">
          <Brand />
          <Hospital session={session} />
          <NavLinks session={session} />
        </div>
        <SignOut session={session} />
      </aside>

      <div className="sticky top-0 z-40 bg-sidebar bg-[image:var(--sidebar-glow)] flex items-center justify-between px-4 py-2.5 text-sidebar-foreground lg:hidden">
        <Brand />
        <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
          <SheetTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              aria-label="Open menu"
              className="text-white hover:bg-white/10 hover:text-white focus-visible:outline-sidebar-ring"
            >
              <Menu aria-hidden />
            </Button>
          </SheetTrigger>
          <SheetContent
            side="left"
            className="flex w-72 flex-col justify-between gap-6 overflow-y-auto border-sidebar-border bg-sidebar bg-[image:var(--sidebar-glow)] p-4 text-sidebar-foreground [&_[data-slot=sheet-close]]:text-white [&_[data-slot=sheet-close]]:hover:bg-white/10"
          >
            <div className="flex flex-col gap-6">
              <SheetHeader className="p-0">
                <SheetTitle className="text-white">Menu</SheetTitle>
                <SheetDescription className="sr-only">Pages you can open</SheetDescription>
              </SheetHeader>
              <Hospital session={session} />
              <NavLinks session={session} onNavigate={() => setMenuOpen(false)} />
            </div>
            <SignOut session={session} />
          </SheetContent>
        </Sheet>
      </div>

      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-6xl px-4 py-6 outline-none md:px-8 md:py-10">
        <div key={pathname} className="animate-page-in">
          {children}
        </div>
      </main>
    </div>
  );
}
