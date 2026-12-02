"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowDownLeft, ArrowUpRight, ChevronRight, History, Plus, ReceiptText, Ticket } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { trustPayClient } from "@/lib/api/client";
import type { WalletActivityItem } from "@/lib/api/types";
import { formatOperationLabel, formatVnDay, formatVnTime, formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

const VN_DAY_KEY = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Ho_Chi_Minh",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

const VN_SHORT_DATE = new Intl.DateTimeFormat("vi-VN", {
  timeZone: "Asia/Ho_Chi_Minh",
  day: "2-digit",
  month: "2-digit",
});

function formatCompactWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  const todayKey = VN_DAY_KEY.format(new Date());
  const itemKey = VN_DAY_KEY.format(date);
  const time = formatVnTime(iso);
  if (itemKey === todayKey) return `Hôm nay, ${time}`;
  return `${VN_SHORT_DATE.format(date)}, ${time}`;
}

function ActivityIcon({ item }: { item: WalletActivityItem }) {
  const props = { "aria-hidden": true as const, className: "size-[18px]", strokeWidth: 1.85 };
  if (item.operation === "TOPUP") return <Plus {...props} />;
  if (item.operation === "PAY_BILL") return <ReceiptText {...props} />;
  if (item.operation === "CINEMA_CHECKOUT") return <Ticket {...props} />;
  return item.direction === "OUTGOING" ? <ArrowUpRight {...props} /> : <ArrowDownLeft {...props} />;
}

export function WalletActivity({
  limit,
  variant = "grouped",
}: {
  limit: number;
  variant?: "grouped" | "compact";
}) {
  const activity = useQuery({
    queryKey: ["walletActivity", limit],
    queryFn: () => trustPayClient.getWalletActivity(limit),
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
  });

  if (activity.isPending) {
    return (
      <p role="status" className="rounded-[22px] bg-card px-4 py-5 text-sm text-muted-foreground ring-1 ring-border/80">
        Đang tải giao dịch…
      </p>
    );
  }
  if (activity.isError && !activity.data) {
    return (
      <div className="space-y-3 rounded-[22px] bg-card p-4 ring-1 ring-border/80">
        <p role="alert" className="text-sm text-destructive">{activity.error.message}</p>
        <Button variant="outline" onClick={() => void activity.refetch()} disabled={activity.isFetching}>Thử lại</Button>
      </div>
    );
  }
  if (!activity.data.items.length) {
    return (
      <div className="flex items-center gap-3 rounded-[22px] bg-card px-4 py-5 ring-1 ring-border/80">
        <span className="grid size-10 shrink-0 place-items-center rounded-full bg-muted text-muted-foreground">
          <History className="size-4" aria-hidden="true" />
        </span>
        <p className="text-sm text-muted-foreground">Chưa có giao dịch trong ví của bạn.</p>
      </div>
    );
  }

  if (variant === "compact") {
    return (
      <ul className="divide-y divide-border/80 overflow-hidden rounded-[22px] bg-card px-3.5 ring-1 ring-border/80 sm:px-4">
        {activity.data.items.map((item) => (
          <ActivityRow key={item.id} item={item} compact />
        ))}
      </ul>
    );
  }

  const byDay = new Map<string, WalletActivityItem[]>();
  for (const item of activity.data.items) {
    const day = formatVnDay(item.occurredAt);
    const items = byDay.get(day);
    if (items) items.push(item);
    else byDay.set(day, [item]);
  }

  return (
    <div className="space-y-4">
      {Array.from(byDay, ([day, items]) => (
        <section key={day} aria-label={day} className="space-y-2">
          <h3 className="px-1 text-xs font-semibold capitalize text-muted-foreground">{day}</h3>
          <ul className="divide-y divide-border/80 overflow-hidden rounded-[22px] bg-card px-3.5 ring-1 ring-border/80 sm:px-4">
            {items.map((item) => <ActivityRow key={item.id} item={item} />)}
          </ul>
        </section>
      ))}
    </div>
  );
}

function ActivityRow({ item, compact = false }: { item: WalletActivityItem; compact?: boolean }) {
  const outgoing = item.direction === "OUTGOING";
  const label = item.operation === "TOPUP"
    ? "Nạp tiền mô phỏng"
    : outgoing
      ? formatOperationLabel(item.operation)
      : "Tiền vào";

  const content = (
    <>
      <span className="grid size-11 shrink-0 place-items-center rounded-full bg-muted text-foreground">
        <ActivityIcon item={item} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block break-words text-sm font-semibold text-foreground">{item.counterpartyName}</span>
        <span className="block text-xs leading-relaxed text-muted-foreground">
          {label}
          <span className="ml-1.5 tabular-nums">
            · {compact ? formatCompactWhen(item.occurredAt) : formatVnTime(item.occurredAt)}
          </span>
        </span>
        {item.note && <span className="block break-words text-xs text-muted-foreground">{item.note}</span>}
      </span>
      <span
        className={cn(
          "min-w-0 max-w-[42%] break-words text-right text-sm font-semibold tabular-nums",
          outgoing ? "text-outgoing" : "text-success",
        )}
      >
        {outgoing ? "−" : "+"}{formatVnd(item.amountVnd)}
      </span>
    </>
  );

  return (
    <li>
      {item.transactionId ? (
        <Link
          href={`/transactions/${item.transactionId}`}
          className="flex min-h-15 items-center gap-3 rounded-xl px-1 py-3 transition-colors hover:bg-muted/50 focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-ring"
        >
          {content}
          <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        </Link>
      ) : (
        <div className="flex min-h-15 items-center gap-3 px-1 py-3">{content}</div>
      )}
    </li>
  );
}
