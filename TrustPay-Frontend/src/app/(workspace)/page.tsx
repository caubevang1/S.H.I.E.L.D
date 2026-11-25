"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, BotMessageSquare, ChartPie, Mic, ReceiptText, Send, Wallet } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { useAssistantEntry } from "@/features/assistant/assistant-entry";
import { TopUp } from "@/features/wallet/top-up";
import { WalletActivity } from "@/features/wallet/wallet-activity";
import { trustPayClient } from "@/lib/api/client";
import { formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

const ACTIONS = [
  { title: "Chuyển tiền", icon: Send, intent: "transfer", hint: "Bạn muốn chuyển bao nhiêu và cho ai?" },
  { title: "Hóa đơn điện", icon: ReceiptText, intent: "bill", hint: "Bạn muốn xem hay thanh toán hóa đơn điện?" },
  { title: "Lập kế hoạch", icon: ChartPie, intent: "plan", hint: "Bạn đang muốn để dành cho khoản nào?" },
] as const;

type Intent = (typeof ACTIONS)[number]["intent"];

export default function HomePage() {
  const router = useRouter();
  const { prepareEntry } = useAssistantEntry();
  const input = useRef<HTMLTextAreaElement>(null);
  const submitting = useRef(false);
  const [text, setText] = useState("");
  const [intent, setIntent] = useState<Intent | null>(null);
  const [navigating, setNavigating] = useState(false);
  const wallet = useQuery({
    queryKey: ["wallet"],
    queryFn: () => trustPayClient.getWallet(),
    refetchOnMount: "always",
  });
  const bills = useQuery({
    queryKey: ["walletBills"],
    queryFn: () => trustPayClient.getWalletBills(),
    refetchOnMount: "always",
  });
  const unpaid = bills.data?.items.find((bill) => bill.status === "UNPAID");
  const hint = ACTIONS.find((action) => action.intent === intent)?.hint ?? "Nhập việc bạn muốn làm trong ví…";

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
    <div className="mx-auto max-w-3xl space-y-7 sm:space-y-9">
      <section aria-labelledby="home-wallet" className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 border-b border-foreground/10 pb-5">
        <div className="flex min-w-0 items-center gap-3">
          <span className="grid size-10 shrink-0 place-items-center rounded-[13px] bg-secondary text-secondary-foreground">
            <Wallet aria-hidden="true" className="size-5" />
          </span>
          <div className="min-w-0">
            <h2 id="home-wallet" className="text-xs font-medium text-muted-foreground">Số dư ví mô phỏng</h2>
            <p data-testid="dashboard-wallet-balance" className="mt-0.5 break-words text-xl leading-tight font-semibold tracking-tight tabular-nums sm:text-2xl">
              {wallet.data ? formatVnd(wallet.data.balanceVnd) : "—"}
            </p>
          </div>
        </div>
        <TopUp />
        {wallet.isError && !wallet.data && (
          <div className="flex w-full flex-wrap items-center gap-2">
            <p role="alert" className="text-sm text-destructive">Chưa tải được số dư.</p>
            <Button variant="ghost" size="sm" onClick={() => void wallet.refetch()}>Thử lại</Button>
          </div>
        )}
      </section>

      <section aria-labelledby="home-request">
        <div className="mb-4 flex items-center gap-3 sm:mb-5">
          <div className="min-w-0">
            <p className="mb-1 flex items-center gap-1.5 text-sm font-semibold text-accent">
              <BotMessageSquare className="size-4" aria-hidden="true" /> Trợ lý AI
            </p>
            <h1 id="home-request" className="text-[clamp(1.65rem,7vw,2.5rem)] leading-tight font-bold tracking-[-0.04em]">Bạn muốn làm gì?</h1>
          </div>
        </div>

        <form onSubmit={send} aria-labelledby="home-request" className="overflow-hidden rounded-[24px] bg-card shadow-sm ring-1 ring-foreground/10">
          <fieldset className="m-0 min-w-0 border-0 p-0" disabled={navigating}>
            <legend className="sr-only">Soạn yêu cầu cho trợ lý AI</legend>
            <div className="grid grid-cols-3 divide-x divide-foreground/10 border-b border-foreground/10 bg-muted/45">
              {ACTIONS.map(({ title, icon: Icon, intent: action }) => (
                <button type="button" key={action} aria-pressed={intent === action} onClick={() => {
                  setIntent(action);
                  input.current?.focus();
                }} className={cn(
                  "flex min-h-14 min-w-0 flex-wrap items-center justify-center gap-x-1.5 gap-y-0.5 px-1 py-2 text-center text-xs leading-snug font-semibold hover:bg-secondary focus-visible:z-10 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring sm:px-2 sm:text-sm",
                  intent === action ? "bg-secondary text-secondary-foreground" : "text-foreground",
                )}>
                  <Icon className="size-4 shrink-0 text-accent" aria-hidden="true" />
                  <span>{title}</span>
                </button>
              ))}
            </div>

            <div className="space-y-2 p-3.5 sm:p-5">
              {intent === "bill" && unpaid && (
                <p className="text-xs text-muted-foreground">
                  Hóa đơn điện chưa trả <strong className="text-foreground">{formatVnd(unpaid.amountVnd)}</strong>
                </p>
              )}
              <textarea
                ref={input}
                aria-label="Yêu cầu của bạn"
                rows={2}
                maxLength={2000}
                placeholder={hint}
                value={text}
                onChange={(event) => setText(event.target.value)}
                className="block min-h-[4.5rem] w-full resize-none rounded-[14px] border border-input bg-background p-3 text-base leading-relaxed placeholder:text-muted-foreground focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring"
              />
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Link href="/assistant" className="inline-flex min-h-11 items-center gap-1.5 rounded-lg px-1 text-xs font-semibold text-accent hover:underline sm:text-sm">
                  <Mic className="size-4" aria-hidden="true" /> Dùng giọng nói
                </Link>
                <Button type="submit" disabled={!text.trim() || navigating}>
                  {navigating ? "Đang mở trợ lý…" : "Gửi yêu cầu"} <ArrowRight aria-hidden="true" />
                </Button>
              </div>
            </div>
          </fieldset>
        </form>
      </section>

      <section aria-labelledby="home-activity" className="min-w-0 space-y-2">
        <div className="flex items-center justify-between gap-3">
          <h2 id="home-activity" className="text-[18px] font-semibold">Giao dịch gần đây</h2>
          <Link href="/transactions" className="inline-flex min-h-11 shrink-0 items-center gap-1 rounded-lg text-sm font-semibold text-accent hover:underline">
            Xem lịch sử <ArrowRight aria-hidden="true" className="size-4" />
          </Link>
        </div>
        <WalletActivity limit={5} />
      </section>
    </div>
  );
}
