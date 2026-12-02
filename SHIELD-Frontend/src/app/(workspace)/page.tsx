"use client";

import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  ArrowUpRight,
  Bell,
  ChevronRight,
  Eye,
  EyeOff,
  Mic,
  PiggyBank,
  ReceiptText,
  Sparkles,
  Ticket,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { useCurrentUser } from "@/features/account/session";
import { useAssistantEntry } from "@/features/assistant/assistant-entry";
import { TopUp } from "@/features/wallet/top-up";
import { WalletActivity } from "@/features/wallet/wallet-activity";
import { shieldClient } from "@/lib/api/client";
import { formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

type HomeIntent = "transfer" | "bill" | "plan" | "cinema";

const INTENT_HINTS: Record<HomeIntent, string> = {
  transfer: "Bạn muốn chuyển bao nhiêu và cho ai?",
  bill: "Bạn muốn xem hay thanh toán hóa đơn điện?",
  plan: "Bạn đang muốn để dành cho khoản nào?",
  cinema: "Bạn muốn đặt mấy vé xem phim?",
};

const QUICK_TILES = [
  { title: "Hóa đơn", icon: ReceiptText, intent: "bill" as const },
  { title: "Kế hoạch", icon: PiggyBank, intent: "plan" as const },
  { title: "Vé phim", icon: Ticket, intent: "cinema" as const },
] as const;

function getVnGreeting(): string {
  const hourStr = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Ho_Chi_Minh",
    hour: "numeric",
    hour12: false,
  }).format(new Date());
  const hour = Number.parseInt(hourStr, 10);
  if (hour >= 5 && hour < 12) return "Chào buổi sáng,";
  if (hour >= 12 && hour < 18) return "Chào buổi chiều,";
  return "Chào buổi tối,";
}

function maskWalletId(walletId: string): string {
  const compact = walletId.replace(/[^a-zA-Z0-9]/g, "").toUpperCase();
  const tail = compact.slice(-4) || "0000";
  return `Ví S.H.I.E.L.D •••• ${tail}`;
}

export default function HomePage() {
  const router = useRouter();
  const { prepareEntry } = useAssistantEntry();
  const { data: user } = useCurrentUser();
  const input = useRef<HTMLInputElement>(null);
  const submitting = useRef(false);
  const [text, setText] = useState("");
  const [intent, setIntent] = useState<HomeIntent | null>(null);
  const [navigating, setNavigating] = useState(false);
  const [balanceHidden, setBalanceHidden] = useState(false);
  const [topUpNotice, setTopUpNotice] = useState<string | null>(null);

  const wallet = useQuery({
    queryKey: ["wallet"],
    queryFn: () => shieldClient.getWallet(),
    refetchOnMount: "always",
  });
  const bills = useQuery({
    queryKey: ["walletBills"],
    queryFn: () => shieldClient.getWalletBills(),
    refetchOnMount: "always",
  });
  const unpaid = bills.data?.items.find((bill) => bill.status === "UNPAID");
  const hint = intent ? INTENT_HINTS[intent] : "Nhập việc bạn muốn làm trong ví…";

  function selectIntent(next: HomeIntent) {
    setIntent(next);
    input.current?.focus();
  }

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const request = text.trim();
    if (!request || submitting.current) return;
    submitting.current = true;
    setNavigating(true);
    const entryId = prepareEntry(request);
    router.push(`/assistant?entry=${entryId}`);
  }

  return (
    <div className="mx-auto max-w-3xl space-y-5 sm:space-y-6">
      <section aria-labelledby="home-wallet" className="hero-card-surface rounded-[28px] p-5 shadow-sm sm:p-6">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-xs font-medium text-hero-muted">{getVnGreeting()}</p>
            <p className="mt-0.5 truncate text-base font-semibold text-white sm:text-lg">
              {user?.displayName ?? "S.H.I.E.L.D"}
            </p>
          </div>
          <Link
            href="/settings/security"
            aria-label="Nhật ký an toàn AgentShield"
            className="grid size-10 shrink-0 place-items-center rounded-full bg-white text-[#111214] shadow-xs transition-colors hover:bg-white/90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
          >
            <Bell className="size-[18px]" aria-hidden="true" />
          </Link>
        </div>

        <div className="mt-5 space-y-1.5">
          <div className="flex items-center gap-2">
            <h2 id="home-wallet" className="text-xs font-medium text-hero-muted">
              Số dư ví mô phỏng
            </h2>
            <button
              type="button"
              aria-label={balanceHidden ? "Hiện số dư" : "Ẩn số dư"}
              aria-pressed={balanceHidden}
              onClick={() => setBalanceHidden((prev) => !prev)}
              className="grid size-7 place-items-center rounded-full text-hero-muted transition-colors hover:bg-white/10 hover:text-white focus-visible:outline-2 focus-visible:outline-white"
            >
              {balanceHidden ? <EyeOff className="size-3.5" aria-hidden="true" /> : <Eye className="size-3.5" aria-hidden="true" />}
            </button>
          </div>
          <p
            data-testid="dashboard-wallet-balance"
            className="break-words text-[30px] leading-tight font-bold tracking-tight text-white tabular-nums sm:text-[36px]"
          >
            {wallet.data ? (balanceHidden ? "•••••••• ₫" : formatVnd(wallet.data.balanceVnd)) : "—"}
          </p>
          {wallet.data && (
            <p className="font-mono text-xs text-hero-muted">{maskWalletId(wallet.data.walletId)}</p>
          )}
          {wallet.isError && !wallet.data && (
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <p role="alert" className="text-xs text-red-300">Chưa tải được số dư.</p>
              <button
                type="button"
                onClick={() => void wallet.refetch()}
                className="rounded-lg bg-white/15 px-2.5 py-1 text-xs font-semibold text-white hover:bg-white/25"
              >
                Thử lại
              </button>
            </div>
          )}
        </div>

        <div className="mt-5 grid grid-cols-2 gap-3">
          <TopUp variant="hero" onNotice={setTopUpNotice} />
          <button
            type="button"
            onClick={() => selectIntent("transfer")}
            className="inline-flex h-12 w-full items-center justify-center gap-2 rounded-2xl border border-white/15 bg-white/12 px-4 text-sm font-semibold text-white transition-colors hover:bg-white/18 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
          >
            <ArrowUpRight className="size-4 shrink-0" aria-hidden="true" />
            <span>Chuyển tiền</span>
          </button>
        </div>
      </section>

      {topUpNotice && (
        <p
          role="status"
          className="rounded-2xl bg-muted px-4 py-2.5 text-sm font-medium text-foreground ring-1 ring-border/80"
        >
          {topUpNotice}
        </p>
      )}

      <section
        aria-labelledby="home-request"
        className="space-y-3 rounded-[22px] bg-muted p-3.5 ring-1 ring-border/70 dark:bg-card sm:p-4"
      >
        <div className="flex items-center gap-3">
          <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-card text-foreground shadow-xs ring-1 ring-border/70 dark:bg-secondary">
            <Sparkles className="size-[18px]" aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1">
            <h2 id="home-request" className="text-sm font-semibold tracking-tight text-foreground">
              Trợ lý tài chính AI
            </h2>
            {intent === "bill" && unpaid ? (
              <p className="text-xs text-muted-foreground">
                Hóa đơn điện chưa trả <strong className="text-foreground">{formatVnd(unpaid.amountVnd)}</strong>
              </p>
            ) : (
              <p className="truncate text-xs text-muted-foreground">
                Nhập hoặc nói để chuyển tiền, trả hóa đơn
              </p>
            )}
          </div>
          <Link
            href="/assistant"
            aria-label="Mở hội thoại"
            className="grid size-9 shrink-0 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-card hover:text-foreground"
          >
            <ChevronRight className="size-4" aria-hidden="true" />
          </Link>
        </div>

        <form onSubmit={send} aria-labelledby="home-request">
          <fieldset className="m-0 min-w-0 border-0 p-0" disabled={navigating}>
            <legend className="sr-only">Soạn yêu cầu cho trợ lý AI</legend>
            <div className="flex items-center gap-1.5 rounded-2xl bg-card p-1.5 pl-3.5 ring-1 ring-border focus-within:ring-2 focus-within:ring-ring dark:bg-background">
              <input
                ref={input}
                type="text"
                aria-label="Yêu cầu của bạn"
                maxLength={2000}
                placeholder={hint}
                value={text}
                onChange={(event) => setText(event.target.value)}
                className="min-w-0 flex-1 bg-transparent py-2 text-base text-foreground placeholder:text-muted-foreground outline-none"
              />
              <Link
                href="/assistant"
                aria-label="Dùng giọng nói"
                className="grid size-10 shrink-0 place-items-center rounded-xl text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <Mic className="size-[18px]" aria-hidden="true" />
              </Link>
              <Button
                type="submit"
                aria-label="Gửi yêu cầu"
                disabled={!text.trim() || navigating}
                className="h-10 shrink-0 rounded-xl px-3.5 text-xs font-semibold sm:text-sm"
              >
                <span>{navigating ? "Đang mở…" : "Gửi"}</span>
                <ArrowRight className="size-4" aria-hidden="true" />
              </Button>
            </div>
          </fieldset>
        </form>
      </section>

      <section aria-labelledby="home-quick-actions" className="space-y-3">
        <h2 id="home-quick-actions" className="text-base font-semibold tracking-tight text-foreground">
          Tác vụ nhanh
        </h2>
        <div className="grid grid-cols-4 gap-2.5 sm:gap-3">
          {QUICK_TILES.map(({ title, icon: Icon, intent: action }) => {
            const active = intent === action;
            return (
              <button
                key={action}
                type="button"
                aria-pressed={active}
                onClick={() => selectIntent(action)}
                className={cn(
                  "relative flex min-h-[76px] flex-col items-center justify-center gap-2 rounded-[18px] px-1.5 py-3 text-center text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
                  active
                    ? "bg-card text-foreground ring-2 ring-foreground/85"
                    : "bg-muted text-foreground ring-1 ring-border/70 hover:bg-secondary dark:bg-card",
                )}
              >
                {action === "bill" && unpaid && (
                  <span
                    aria-hidden="true"
                    className="absolute top-2.5 right-2.5 size-2 rounded-full bg-outgoing"
                  />
                )}
                <Icon className="size-5 shrink-0" aria-hidden="true" strokeWidth={1.85} />
                <span className="leading-tight">{title}</span>
              </button>
            );
          })}
          <Link
            href="/assistant"
            className="flex min-h-[76px] flex-col items-center justify-center gap-2 rounded-[18px] bg-muted px-1.5 py-3 text-center text-xs font-medium text-foreground ring-1 ring-border/70 transition-colors hover:bg-secondary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring dark:bg-card"
          >
            <Mic className="size-5 shrink-0" aria-hidden="true" strokeWidth={1.85} />
            <span className="leading-tight">Giọng nói</span>
          </Link>
        </div>
      </section>

      <section aria-labelledby="home-activity" className="min-w-0 space-y-2.5">
        <div className="flex items-center justify-between gap-3">
          <h2 id="home-activity" className="text-base font-semibold tracking-tight text-foreground">
            Hoạt động gần đây
          </h2>
          <Link
            href="/transactions"
            className="inline-flex min-h-11 shrink-0 items-center rounded-lg px-1 text-sm font-semibold text-accent hover:underline"
          >
            Xem tất cả
          </Link>
        </div>
        <WalletActivity limit={5} variant="compact" />
      </section>
    </div>
  );
}
