"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Suspense, type ReactNode } from "react";
import useSWR from "swr";

import { Button, Logo, cx } from "@/components/ui";
import { fetcher } from "@/lib/api";
import type { User } from "@/lib/types";

export function useMe() {
  return useSWR<User>("/auth/me", fetcher, { revalidateOnFocus: false });
}

export function AppShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const { data: me } = useMe();

  async function signOut() {
    await fetch("/api/auth/logout", { method: "POST" });
    router.replace("/login");
    router.refresh();
  }

  return (
    <div className="flex min-h-full flex-1 flex-col">
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/90 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-6 px-4 sm:px-6">
          <Link href="/dashboard">
            <Logo />
          </Link>
          {/* Active-link state reads the URL at request time, so it streams in behind Suspense. */}
          <Suspense fallback={<NavLinks isAdmin={me?.role === "admin"} pathname="" />}>
            <ActiveNav isAdmin={me?.role === "admin"} />
          </Suspense>
          <div className="ml-auto flex items-center gap-3 text-sm">
            {me && (
              <span className="hidden text-slate-600 sm:inline">
                {me.name || me.email}
                {me.role === "admin" && (
                  <span className="ml-2 rounded bg-slate-900 px-1.5 py-0.5 text-[10px] font-semibold tracking-wide text-white uppercase">
                    Admin
                  </span>
                )}
              </span>
            )}
            <Button variant="ghost" onClick={signOut}>
              Sign out
            </Button>
          </div>
        </div>
      </header>
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6">{children}</main>
    </div>
  );
}

function ActiveNav({ isAdmin }: { isAdmin: boolean }) {
  return <NavLinks isAdmin={isAdmin} pathname={usePathname()} />;
}

function NavLinks({ isAdmin, pathname }: { isAdmin: boolean; pathname: string }) {
  const nav = [
    { href: "/dashboard", label: "Briefs" },
    ...(isAdmin ? [{ href: "/admin", label: "Admin" }] : []),
  ];
  return (
    <nav className="flex gap-1 text-sm">
      {nav.map((n) => (
        <Link
          key={n.href}
          href={n.href}
          className={cx(
            "rounded-md px-3 py-1.5 font-medium",
            pathname.startsWith(n.href)
              ? "bg-slate-100 text-slate-900"
              : "text-slate-600 hover:text-slate-900",
          )}
        >
          {n.label}
        </Link>
      ))}
    </nav>
  );
}
