"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  CalendarDays,
  CalendarPlus,
  ChartColumn,
  LoaderCircle,
  LogOut,
  Menu,
  MessageSquareText,
  ScrollText,
  Settings,
  Stethoscope,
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
import { isApiError } from "@slotsense/api-client/errors";
import type { StaffUser } from "@/lib/api/schemas";
import { cn } from "@slotsense/ui/utils";

type NavItem = { href: string; label: string; icon: LucideIcon };

const DAILY: NavItem[] = [
  { href: "/", label: "Today", icon: CalendarDays },
  { href: "/book", label: "Book appointment", icon: CalendarPlus },
  { href: "/patients", label: "Patients and families", icon: UsersRound },
];

const ADMIN: NavItem[] = [
  { href: "/admin/doctors", label: "Doctors and hours", icon: Stethoscope },
  { href: "/admin/faq", label: "Clinic answers", icon: MessageSquareText },
  { href: "/admin/metrics", label: "Weekly numbers", icon: ChartColumn },
  { href: "/admin/audit", label: "Activity log", icon: ScrollText },
  { href: "/admin/staff", label: "Staff accounts", icon: Users },
  { href: "/admin/settings", label: "Clinic settings", icon: Settings },
];

function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

function NavLinks({ user, onNavigate }: { user: StaffUser; onNavigate?: () => void }) {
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

  return (
    <nav aria-label="Main" className="flex flex-col gap-7">
      <div className="flex flex-col gap-2">
        <p id="daily-nav-heading" className="px-3 text-caption font-medium text-sidebar-muted">
          Daily work
        </p>
        <ul aria-labelledby="daily-nav-heading" className="flex flex-col gap-0.5">
          {DAILY.map(renderItem)}
        </ul>
      </div>
      {user.role === "admin" ? (
        <div className="flex flex-col gap-2">
          <p id="admin-nav-heading" className="px-3 text-caption font-medium text-sidebar-muted">
            Clinic admin
          </p>
          <ul aria-labelledby="admin-nav-heading" className="flex flex-col gap-0.5">
            {ADMIN.map(renderItem)}
          </ul>
        </div>
      ) : null}
    </nav>
  );
}

function SignOut({ user }: { user: StaffUser }) {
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
          <p className="text-caption text-sidebar-muted">{user.role === "admin" ? "Clinic admin" : "Receptionist"}</p>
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

export function AppShell({ user, children }: { user: StaffUser; children: ReactNode }) {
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
          <NavLinks user={user} />
        </div>
        <SignOut user={user} />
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
              <NavLinks user={user} onNavigate={() => setMenuOpen(false)} />
            </div>
            <SignOut user={user} />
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
