"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  BotMessageSquare,
  History,
  Home,
  PanelRightClose,
  PanelRightOpen,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Wallet,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { DemoNotice } from "@/components/shared/demo-notice";
import { ThemeToggle } from "@/components/theme-toggle";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { setGlobalAuthRequiredHandler, trustPayClient } from "@/lib/api/client";
import { formatUtcToVnTime, formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/dashboard", label: "Trang chủ", icon: Home },
  { href: "/assistant", label: "Trợ lý AI", icon: BotMessageSquare },
  { href: "/transactions", label: "Giao dịch", icon: History },
  { href: "/security", label: "AgentShield", icon: ShieldCheck },
  { href: "/arena", label: "Arena (Đọc)", icon: ShieldAlert },
  { href: "/evaluation", label: "Đánh giá", icon: BarChart3 },
];

const MOBILE_NAV = NAV_ITEMS.slice(0, 4);

export function WorkspaceShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const [shieldOpen, setShieldOpen] = useState(true);
  const [resetting, setResetting] = useState(false);
  const [sessionEpoch, setSessionEpoch] = useState(0);

  const isPublicReportRoute =
    pathname === "/arena" ||
    pathname.startsWith("/arena/") ||
    pathname === "/evaluation" ||
    pathname.startsWith("/evaluation/");
  const isPublicReportRouteRef = useRef(isPublicReportRoute);

  useEffect(() => {
    isPublicReportRouteRef.current = isPublicReportRoute;
  }, [isPublicReportRoute]);

  useEffect(() => {
    setGlobalAuthRequiredHandler(() => {
      if (isPublicReportRouteRef.current) {
        return;
      }
      queryClient.clear();
      setSessionEpoch((prev) => prev + 1);
      router.replace("/");
    });
    return () => {
      setGlobalAuthRequiredHandler(null);
    };
  }, [queryClient, router]);

  const walletQuery = useQuery({
    queryKey: ["wallet"],
    retry: false,
    queryFn: () =>
      trustPayClient.getWallet(() => {
        if (isPublicReportRouteRef.current) {
          return;
        }
        queryClient.clear();
        setSessionEpoch((prev) => prev + 1);
        router.replace("/");
      }),
  });

  const isGuestPublicView = isPublicReportRoute && !walletQuery.data;

  const eventsQuery = useQuery({
    queryKey: ["securityEvents"],
    queryFn: () => trustPayClient.listSecurityEvents(),
    enabled: Boolean(walletQuery.data),
  });

  async function handleResetSession() {
    setResetting(true);
    try {
      await trustPayClient.resetSession();
      queryClient.clear();
      setSessionEpoch((prev) => prev + 1);
      await queryClient.invalidateQueries();
      router.refresh();
    } finally {
      setResetting(false);
    }
  }

  return (
    <div className="min-h-screen flex flex-col bg-background text-foreground">
      <header className="sticky top-0 z-30 border-b border-border bg-card/95 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-[1600px] items-center justify-between gap-3 px-4">
          <div className="flex items-center gap-3">
            <Link href="/dashboard" className="flex items-center gap-2 font-semibold text-primary">
              <ShieldCheck className="size-5 text-accent" />
              <span>TrustPay AI</span>
            </Link>
            <Badge variant="outline" className="hidden sm:inline-flex font-mono text-[11px]">
              AgentShield ON
            </Badge>
            {trustPayClient.isMockMode && (
              <Badge variant="secondary" className="text-[11px]">
                Mock Contract Mode
              </Badge>
            )}
          </div>

          <div className="hidden lg:block max-w-xl flex-1">
            <DemoNotice compact />
          </div>

          <div className="flex items-center gap-2">
            {isGuestPublicView ? (
              <Link
                href="/"
                data-testid="guest-start-demo-link"
                className="inline-flex min-h-9 items-center rounded-md border border-border bg-primary px-3 text-xs font-medium text-primary-foreground hover:bg-primary/90"
              >
                Bắt đầu phiên demo
              </Link>
            ) : (
              <Button
                variant="outline"
                size="sm"
                data-testid="reset-session-btn"
                onClick={handleResetSession}
                disabled={resetting}
                className="min-h-9 gap-1.5"
              >
                <RotateCcw className="size-3.5" />
                <span className="hidden sm:inline">{resetting ? "Đang đặt lại..." : "Reset phiên"}</span>
              </Button>
            )}
            <Button
              variant="ghost"
              size="icon"
              className="hidden xl:inline-flex"
              aria-label={shieldOpen ? "Thu gọn AgentShield panel" : "Mở AgentShield panel"}
              onClick={() => setShieldOpen((prev) => !prev)}
            >
              {shieldOpen ? <PanelRightClose className="size-4" /> : <PanelRightOpen className="size-4" />}
            </Button>
            <ThemeToggle />
          </div>
        </div>
      </header>

      <div className="mx-auto flex w-full max-w-[1600px] flex-1">
        {/* Desktop left navigation (240px) */}
        <aside className="hidden md:flex w-60 shrink-0 flex-col border-r border-border bg-card p-4 gap-4">
          <div className="rounded-xl border border-border bg-muted/40 p-3">
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Wallet className="size-3.5 text-primary" />
              <span>{isGuestPublicView ? "Chế độ Khách (Chỉ đọc)" : "Số dư ví demo"}</span>
            </div>
            <p data-testid="wallet-balance-sidebar" className="mt-1 text-xl font-bold tabular-nums text-primary">
              {walletQuery.data ? formatVnd(walletQuery.data.balanceVnd) : isGuestPublicView ? "Chỉ đọc" : "—"}
            </p>
            <p className="mt-0.5 text-[11px] text-muted-foreground">
              {isGuestPublicView
                ? "Không cần phiên để xem Arena & Đánh giá"
                : "Tiền mô phỏng VND · Phí 0 đ"}
            </p>
          </div>

          <nav aria-label="Điều hướng chính" className="flex flex-col gap-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={cn(
                    "flex min-h-11 items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                    active
                      ? "bg-primary text-primary-foreground"
                      : "text-foreground/80 hover:bg-muted hover:text-foreground"
                  )}
                >
                  <Icon className="size-4 shrink-0" />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </nav>

          <div className="mt-auto rounded-lg border border-border p-3 text-xs text-muted-foreground">
            <p className="font-medium text-foreground">Ranh giới bảo mật P0</p>
            <p className="mt-1">AI chỉ đề xuất bản nháp. Chỉ xác nhận trên Trusted Card + Demo PIN mới ghi sổ.</p>
          </div>
        </aside>

        {/* Center workspace */}
        <main className="flex-1 min-w-0 p-4 md:p-6 pb-24 md:pb-6">
          <div className="mb-4 lg:hidden">
            <DemoNotice compact />
          </div>
          <div key={sessionEpoch}>{children}</div>
        </main>

        {/* Desktop right AgentShield trace panel (320px) */}
        {shieldOpen && (
          <aside className="hidden xl:flex w-80 shrink-0 flex-col border-l border-border bg-card p-4 gap-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Activity className="size-4 text-accent" />
                <h2 className="text-sm font-semibold">AgentShield Live Trace</h2>
              </div>
              <Badge variant="outline" className="font-mono text-[10px]">
                Redacted
              </Badge>
            </div>
            <p className="text-xs text-muted-foreground">
              Theo dõi sự kiện bảo mật theo phiên. Không hiển thị PIN, token hoặc raw prompt.
            </p>
            <div className="flex flex-col gap-2 overflow-y-auto">
              {eventsQuery.data?.items?.length ? (
                eventsQuery.data.items.slice(0, 8).map((ev) => (
                  <div key={ev.eventId} className="rounded-lg border border-border bg-muted/30 p-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-[11px]">{ev.source}</span>
                      <Badge
                        variant={ev.decision === "BLOCK" ? "destructive" : "secondary"}
                        className="text-[10px]"
                      >
                        {ev.decision ?? ev.action}
                      </Badge>
                    </div>
                    <p className="mt-1 text-muted-foreground">{ev.reasonCode ?? ev.action}</p>
                    <p className="mt-1 font-mono text-[10px] text-muted-foreground truncate">
                      corr: {ev.correlationId}
                    </p>
                    <p className="mt-0.5 text-[10px] text-muted-foreground">
                      {formatUtcToVnTime(ev.createdAt)}
                    </p>
                  </div>
                ))
              ) : (
                <div className="rounded-lg border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
                  Chưa có sự kiện bảo mật trong phiên này.
                </div>
              )}
            </div>
          </aside>
        )}
      </div>

      {/* Mobile bottom navigation */}
      <nav
        aria-label="Điều hướng di động"
        className="md:hidden fixed bottom-0 inset-x-0 z-30 border-t border-border bg-card/95 backdrop-blur"
      >
        <div className="grid grid-cols-4">
          {MOBILE_NAV.map((item) => {
            const Icon = item.icon;
            const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={cn(
                  "flex min-h-12 flex-col items-center justify-center gap-0.5 py-1.5 text-[11px] font-medium",
                  active ? "text-primary" : "text-muted-foreground"
                )}
              >
                <Icon className="size-4" />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
