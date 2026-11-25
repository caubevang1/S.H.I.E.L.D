"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowDownLeft, ArrowUpRight, ChevronRight, History, Plus } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { trustPayClient } from "@/lib/api/client";
import type { WalletActivityItem } from "@/lib/api/types";
import { formatOperationLabel, formatVnDay, formatVnTime, formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

export function WalletActivity({ limit }: { limit: number }) {
  const activity = useQuery({
    queryKey: ["walletActivity", limit],
    queryFn: () => trustPayClient.getWalletActivity(limit),
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
  });

  if (activity.isPending) {
    return <p role="status" className="rounded-[22px] bg-card px-4 py-5 text-sm text-muted-foreground">Đang tải giao dịch…</p>;
  }
  if (activity.isError && !activity.data) {
    return (
      <div className="space-y-3 rounded-[22px] bg-card p-4">
        <p role="alert" className="text-sm text-destructive">{activity.error.message}</p>
        <Button variant="outline" onClick={() => void activity.refetch()} disabled={activity.isFetching}>Thử lại</Button>
      </div>
    );
  }
  if (!activity.data.items.length) {
    return (
      <div className="flex items-center gap-3 rounded-[22px] bg-card px-4 py-5 ring-1 ring-foreground/10">
        <History className="size-5 shrink-0 text-muted-foreground" aria-hidden="true" />
        <p className="text-sm text-muted-foreground">Chưa có giao dịch trong ví của bạn.</p>
      </div>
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
          <ul className="divide-y divide-foreground/10 overflow-hidden rounded-[22px] bg-card px-3 ring-1 ring-foreground/10 sm:px-4">
            {items.map((item) => <ActivityRow key={item.id} item={item} />)}
          </ul>
        </section>
      ))}
    </div>
  );
}

function ActivityRow({ item }: { item: WalletActivityItem }) {
  const outgoing = item.direction === "OUTGOING";
  const Icon = outgoing ? ArrowUpRight : item.direction === "TOPUP" ? Plus : ArrowDownLeft;
  const label = item.operation === "TOPUP" ? "Nạp tiền mô phỏng" : outgoing
    ? formatOperationLabel(item.operation)
    : "Tiền vào";
  const content = (
    <>
      <span className={cn("grid size-10 shrink-0 place-items-center rounded-xl", outgoing ? "bg-secondary text-secondary-foreground" : "bg-success/10 text-success")}>
        <Icon aria-hidden="true" className="size-[18px]" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block break-words text-sm font-semibold">{item.counterpartyName}</span>
        <span className="block text-xs leading-relaxed text-muted-foreground">{label} <span className="ml-1.5 tabular-nums">{formatVnTime(item.occurredAt)}</span></span>
        {item.note && <span className="block break-words text-xs text-muted-foreground">{item.note}</span>}
      </span>
      <span className={cn("min-w-0 max-w-[42%] break-words text-right text-sm font-semibold tabular-nums", !outgoing && "text-success")}>
        {outgoing ? "−" : "+"}{formatVnd(item.amountVnd)}
      </span>
    </>
  );
  return (
    <li>
      {item.transactionId ? (
        <Link href={`/transactions/${item.transactionId}`} className="flex min-h-14 items-center gap-2.5 rounded-lg px-1 py-3 hover:bg-muted/50 focus-visible:outline-2 focus-visible:outline-offset-[-2px]">
          {content}
          <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
        </Link>
      ) : <div className="flex min-h-14 items-center gap-2.5 px-1 py-3">{content}</div>}
    </li>
  );
}
