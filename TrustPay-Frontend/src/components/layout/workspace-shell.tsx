"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BotMessageSquare, History, House, Settings, UserRound, Wallet } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef } from "react";
import { Brand } from "@/components/layout/brand";
import { Button } from "@/components/ui/button";
import { useCurrentUser } from "@/features/account/session";
import { AssistantEntryProvider } from "@/features/assistant/assistant-entry";
import { setGlobalAuthRequiredHandler, trustPayClient } from "@/lib/api/client";
import { formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/", label: "Trang chủ", icon: House },
  { href: "/assistant", label: "Trợ lý AI", icon: BotMessageSquare },
  { href: "/transactions", label: "Giao dịch", icon: History },
  { href: "/settings", label: "Cài đặt", icon: Settings },
];

function Navigation({ mobile = false, pathname }: { mobile?: boolean; pathname: string }) {
  return (
    <nav
      aria-label={mobile ? "Điều hướng di động" : "Điều hướng chính"}
      className={mobile
        ? "app-tab-bar fixed inset-x-0 bottom-0 z-30 grid h-(--tab-bar-height) grid-cols-4 border-t border-foreground/10 bg-card px-2 pb-[env(safe-area-inset-bottom)] pt-1 md:hidden"
        : "grid gap-2"}
    >
      {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
        const active = pathname === href || (href !== "/" && pathname.startsWith(`${href}/`));
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "min-w-0 focus-visible:outline-2 focus-visible:outline-offset-2",
              mobile
                ? "flex min-h-11 flex-col items-center justify-center gap-1 rounded-xl text-center text-[11px] leading-tight font-medium"
                : "flex min-h-12 items-center gap-3 rounded-[16px] px-4 text-sm font-medium hover:bg-muted",
              active ? "font-semibold text-secondary-foreground" : "text-muted-foreground",
              active && !mobile && "bg-secondary hover:bg-secondary",
            )}
          >
            <span className={cn("grid place-items-center", mobile && "h-7 w-12 rounded-full", active && mobile && "bg-secondary")}>
              <Icon className="size-5 shrink-0" aria-hidden="true" strokeWidth={active ? 2.25 : 1.75} />
            </span>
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
    queryFn: () => trustPayClient.getWallet(),
    enabled: Boolean(user),
    refetchOnWindowFocus: "always",
  });

  if (!user) {
    return (
      <main className="grid min-h-dvh place-items-center p-6">
        <div className="space-y-5 text-center">
          <Brand />
          {session.isError ? (
            <div className="space-y-3">
              <p role="alert" className="text-sm text-destructive">{session.error.message}</p>
              <Button variant="outline" onClick={() => void session.refetch()} disabled={session.isFetching}>Thử lại</Button>
            </div>
          ) : <p role="status" className="text-sm text-muted-foreground">Đang mở TrustPay…</p>}
        </div>
      </main>
    );
  }

  return (
    <div className="min-h-dvh md:grid md:grid-cols-[196px_minmax(0,1fr)] lg:grid-cols-[232px_minmax(0,1fr)]">
      <aside className="sticky top-0 hidden h-dvh flex-col gap-9 overflow-y-auto border-r border-foreground/10 bg-card px-4 py-6 md:flex lg:px-5">
        <Link href="/" aria-label="TrustPay" className="mx-2 w-fit rounded-xl"><Brand /></Link>
        <Navigation pathname={pathname} />
        <div className="mt-auto flex min-w-0 items-center gap-3 border-t border-foreground/10 px-2 pt-4">
          <span className="grid size-9 shrink-0 place-items-center rounded-full bg-secondary text-secondary-foreground">
            <UserRound className="size-4" aria-hidden="true" />
          </span>
          <p className="truncate text-sm font-semibold" title={user.displayName}>{user.displayName}</p>
        </div>
      </aside>
      <div className="min-w-0">
        <header className="border-b border-foreground/10 bg-card pt-[env(safe-area-inset-top)]">
          <div className="mx-auto flex min-h-16 max-w-[1200px] items-center justify-between gap-3 px-4 sm:px-7 lg:px-9">
            <Link href="/" aria-label="TrustPay" className="rounded-xl md:hidden"><Brand /></Link>
            <span className="hidden font-medium text-muted-foreground md:block">Ví mô phỏng</span>
            {pathname !== "/" && <div className="flex min-w-0 items-center gap-2 rounded-full bg-secondary px-3 py-2 text-secondary-foreground" aria-label="Số dư ví mô phỏng">
              <Wallet className="size-4 shrink-0" aria-hidden="true" />
              <span className="truncate text-xs font-semibold tabular-nums sm:text-sm" data-testid="wallet-balance-sidebar">
                {wallet.data ? formatVnd(wallet.data.balanceVnd) : "—"}
              </span>
            </div>}
          </div>
        </header>
        <main className="mx-auto w-full max-w-[1200px] px-4 pt-6 pb-[calc(var(--tab-bar-height)+1.25rem)] sm:px-7 md:pb-10 lg:px-9 lg:pt-8">
          <AssistantEntryProvider key={user.userId}>{children}</AssistantEntryProvider>
        </main>
      </div>
      <Navigation mobile pathname={pathname} />
    </div>
  );
}
