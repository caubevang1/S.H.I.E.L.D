"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { History, House, Settings, Sparkles, Wallet } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef } from "react";
import { Brand } from "@/components/layout/brand";
import { Button } from "@/components/ui/button";
import { useCurrentUser } from "@/features/account/session";
import { AssistantEntryProvider } from "@/features/assistant/assistant-entry";
import { setGlobalAuthRequiredHandler, shieldClient } from "@/lib/api/client";
import { formatVnd } from "@/lib/format";
import { getGivenName, getInitial } from "@/lib/user-name";
import { cn } from "@/lib/utils";

const PRIMARY_NAV_ITEMS = [
  { href: "/", label: "Trang chủ", icon: House },
  { href: "/assistant", label: "Trợ lý AI", icon: Sparkles },
  { href: "/transactions", label: "Giao dịch", icon: History },
] as const;

const DESKTOP_NAV_ITEMS = [
  ...PRIMARY_NAV_ITEMS,
  { href: "/settings", label: "Cài đặt", icon: Settings },
] as const;

function isRouteActive(pathname: string, href: string): boolean {
  return pathname === href || (href !== "/" && pathname.startsWith(`${href}/`));
}

function getRouteTitle(pathname: string): string {
  if (pathname.startsWith("/transactions/")) return "Chi tiết giao dịch";
  if (isRouteActive(pathname, "/settings/security")) return "Nhật ký an toàn";
  return DESKTOP_NAV_ITEMS.find(({ href }) => isRouteActive(pathname, href))?.label ?? "S.H.I.E.L.D";
}

function MobileNavigation({ pathname, displayName }: { pathname: string; displayName: string }) {
  const settingsActive = isRouteActive(pathname, "/settings");
  const initials = getInitial(displayName);

  return (
    <nav
      aria-label="Điều hướng di động"
      className="app-tab-bar fixed inset-x-0 bottom-0 z-30 h-(--tab-bar-height) border-t border-border/80 bg-background/95 px-4 pt-1.5 pb-[max(0.5rem,env(safe-area-inset-bottom))] backdrop-blur-md md:hidden"
    >
      <div className="mx-auto flex h-full max-w-md items-center justify-between gap-2">
        <div className="flex items-center gap-1 rounded-full bg-muted/65 p-1 ring-1 ring-border/70">
          {PRIMARY_NAV_ITEMS.map(({ href, label, icon: Icon }) => {
            const active = isRouteActive(pathname, href);
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex min-h-11 items-center justify-center rounded-full transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
                  active
                    ? "gap-2 bg-card px-3.5 text-xs font-semibold text-foreground shadow-xs ring-1 ring-border/70"
                    : "w-11 text-muted-foreground hover:bg-card/70 hover:text-foreground",
                )}
              >
                <Icon className="size-[18px] shrink-0" aria-hidden="true" strokeWidth={active ? 2.15 : 1.75} />
                <span className={active ? "whitespace-nowrap" : "sr-only"}>{label}</span>
              </Link>
            );
          })}
        </div>

        <Link
          href="/settings"
          aria-label="Cài đặt"
          aria-current={settingsActive ? "page" : undefined}
          className={cn(
            "grid size-11 shrink-0 place-items-center rounded-full text-xs font-bold tracking-tight transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
            settingsActive
              ? "bg-primary text-primary-foreground ring-2 ring-primary/20"
              : "bg-secondary text-foreground ring-1 ring-border hover:bg-muted",
          )}
        >
          {initials}
        </Link>
      </div>
    </nav>
  );
}

function DesktopNavigation({ pathname }: { pathname: string }) {
  return (
    <nav aria-label="Điều hướng chính" className="grid gap-1.5">
      {DESKTOP_NAV_ITEMS.map(({ href, label, icon: Icon }) => {
        const active = isRouteActive(pathname, href);
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex min-h-11 items-center gap-3 rounded-2xl px-3.5 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
              active
                ? "bg-secondary font-semibold text-foreground ring-1 ring-border/70"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <Icon className="size-[18px] shrink-0" aria-hidden="true" strokeWidth={active ? 2.15 : 1.75} />
            {label}
          </Link>
        );
      })}
    </nav>
  );
}

export function WorkspaceShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const queryClient = useQueryClient();
  const session = useCurrentUser();
  const user = session.data;
  const redirecting = useRef(false);

  useEffect(() => {
    function requireLogin() {
      if (redirecting.current) return;
      redirecting.current = true;
      queryClient.clear();
      router.replace("/login");
    }

    setGlobalAuthRequiredHandler(requireLogin);
    if (user === null) requireLogin();
    return () => setGlobalAuthRequiredHandler(null);
  }, [queryClient, router, user]);

  const wallet = useQuery({
    queryKey: ["wallet"],
    queryFn: () => shieldClient.getWallet(),
    enabled: Boolean(user),
    refetchOnWindowFocus: "always",
  });

  if (!user) {
    return (
      <main className="grid min-h-dvh place-items-center bg-background p-6">
        <div className="space-y-5 text-center">
          <Brand />
          {session.isError ? (
            <div className="space-y-3">
              <p role="alert" className="text-sm text-destructive">{session.error.message}</p>
              <Button variant="outline" onClick={() => void session.refetch()} disabled={session.isFetching}>Thử lại</Button>
            </div>
          ) : <p role="status" className="text-sm text-muted-foreground">Đang mở S.H.I.E.L.D…</p>}
        </div>
      </main>
    );
  }

  const isHome = pathname === "/";

  return (
    <div className="min-h-dvh bg-background md:grid md:grid-cols-[204px_minmax(0,1fr)] md:bg-canvas lg:grid-cols-[236px_minmax(0,1fr)]">
      <aside className="sticky top-0 hidden h-dvh flex-col gap-8 overflow-y-auto border-r border-sidebar-border bg-sidebar px-4 py-6 md:flex lg:px-5">
        <Link href="/" aria-label="S.H.I.E.L.D" className="mx-1.5 w-fit rounded-xl"><Brand /></Link>
        <DesktopNavigation pathname={pathname} />
        <div className="mt-auto flex min-w-0 items-center gap-3 border-t border-sidebar-border px-1.5 pt-4">
          <span aria-hidden="true" className="grid size-9 shrink-0 place-items-center rounded-full bg-primary text-sm font-bold text-primary-foreground">
            {getInitial(user.displayName)}
          </span>
          <p className="truncate text-sm font-semibold text-foreground" title={user.displayName}>{getGivenName(user.displayName)}</p>
        </div>
      </aside>
      <div className="min-w-0">
        <header
          className={cn(
            "border-b border-border/80 bg-card/95 pt-[env(safe-area-inset-top)] backdrop-blur-sm",
            isHome ? "hidden md:block" : "block",
          )}
        >
          <div className="mx-auto flex min-h-14 max-w-[1200px] items-center justify-between gap-3 px-4 sm:px-7 md:min-h-16 lg:px-9">
            <h1 className="min-w-0 truncate text-lg font-semibold tracking-tight text-foreground">{getRouteTitle(pathname)}</h1>
            {!isHome && (
              <div
                className="flex min-w-0 items-center gap-2 rounded-full bg-secondary px-3.5 py-1.5 text-secondary-foreground ring-1 ring-border/70"
                aria-label="Số dư ví mô phỏng"
              >
                <Wallet className="size-4 shrink-0" aria-hidden="true" />
                <span className="truncate text-xs font-semibold tabular-nums sm:text-sm" data-testid="wallet-balance-sidebar">
                  {wallet.data ? formatVnd(wallet.data.balanceVnd) : "—"}
                </span>
              </div>
            )}
          </div>
        </header>
        <main
          className={cn(
            "mx-auto w-full max-w-[1200px] px-4 pb-[calc(var(--tab-bar-height)+1.25rem)] sm:px-7 md:pt-7 md:pb-10 lg:px-9 lg:pt-8",
            isHome ? "pt-[max(0.75rem,env(safe-area-inset-top))]" : "pt-5",
          )}
        >
          {/* The top bar (and its h1) is hidden on the mobile home screen. */}
          {isHome && <h1 className="sr-only md:hidden">Trang chủ</h1>}
          <AssistantEntryProvider key={user.userId}>{children}</AssistantEntryProvider>
        </main>
      </div>
      <MobileNavigation pathname={pathname} displayName={user.displayName} />
    </div>
  );
}
