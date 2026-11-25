"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, Film, ReceiptText, Send, Zap } from "lucide-react";
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { trustPayClient } from "@/lib/api/client";
import { formatOperationLabel, formatUtcToVnTime, formatVnd } from "@/lib/format";

const QUICK_ACTIONS = [
  {
    title: "Chuyển tiền",
    description: "Chuyển cho Mẹ 500 nghìn",
    prompt: "Chuyển cho mẹ 500 nghìn",
    icon: Send,
  },
  {
    title: "Hóa đơn điện",
    description: "Thanh toán tiền điện tháng này",
    prompt: "Thanh toán tiền điện tháng này",
    icon: Zap,
  },
  {
    title: "Đặt vé phim",
    description: "Đặt 2 vé xem phim dưới 400 nghìn",
    prompt: "Đặt 2 vé xem phim dưới 400 nghìn",
    icon: Film,
  },
];

export default function DashboardPage() {
  const walletQuery = useQuery({
    queryKey: ["wallet"],
    queryFn: () => trustPayClient.getWallet(),
  });
  const contactsQuery = useQuery({
    queryKey: ["contacts"],
    queryFn: () => trustPayClient.getContacts(),
    enabled: Boolean(walletQuery.data),
  });
  const txQuery = useQuery({
    queryKey: ["transactions"],
    queryFn: () => trustPayClient.listTransactions(),
    enabled: Boolean(walletQuery.data),
  });

  return (
    <div className="space-y-6">
      <div className="grid gap-4 md:grid-cols-3">
        <Card className="md:col-span-2">
          <CardHeader>
            <CardDescription>Ví mô phỏng của phiên hiện tại</CardDescription>
            <CardTitle
              data-testid="dashboard-wallet-balance"
              className="text-3xl font-bold tabular-nums text-primary"
            >
              {walletQuery.isLoading
                ? "Đang tải..."
                : walletQuery.data
                  ? formatVnd(walletQuery.data.balanceVnd)
                  : "Không có dữ liệu"}
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
            <Badge variant="outline">Phí sandbox: 0 đ</Badge>
            <Badge variant="outline">Hạn mức lệnh: ≤ 5.000.000 đ</Badge>
            {walletQuery.data && (
              <span className="font-mono">Wallet: {walletQuery.data.walletId}</span>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardDescription>Danh bạ mẫu trong phiên</CardDescription>
            <CardTitle className="text-lg">
              {contactsQuery.data ? `${contactsQuery.data.items.length} người nhận` : "Đang tải..."}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-1.5 text-xs">
            {contactsQuery.data?.items.slice(0, 4).map((c) => (
              <div key={c.contactId} className="flex items-center justify-between">
                <span className="font-medium">{c.displayName}</span>
                <span className="font-mono text-muted-foreground">{c.maskedAccount}</span>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      <section className="space-y-3">
        <h2 className="text-base font-semibold">Thao tác nhanh qua Trợ lý AI</h2>
        <div className="grid gap-3 sm:grid-cols-3">
          {QUICK_ACTIONS.map((action) => {
            const Icon = action.icon;
            return (
              <Link
                key={action.title}
                href={`/assistant?prompt=${encodeURIComponent(action.prompt)}`}
                className="group rounded-xl border border-border bg-card p-4 transition-colors hover:border-accent"
              >
                <div className="flex items-center justify-between">
                  <Icon className="size-5 text-primary" />
                  <ArrowUpRight className="size-4 text-muted-foreground group-hover:text-accent" />
                </div>
                <p className="mt-3 font-semibold text-sm">{action.title}</p>
                <p className="mt-1 text-xs text-muted-foreground">&ldquo;{action.prompt}&rdquo;</p>
              </Link>
            );
          })}
        </div>
      </section>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <div>
            <CardTitle className="text-base">Giao dịch gần đây</CardTitle>
            <CardDescription>Chỉ hiển thị giao dịch đã commit thành công trên PostgreSQL.</CardDescription>
          </div>
          <Link href="/transactions" className="text-xs font-medium text-accent hover:underline">
            Xem tất cả
          </Link>
        </CardHeader>
        <CardContent>
          {txQuery.isLoading ? (
            <p className="text-sm text-muted-foreground">Đang tải lịch sử...</p>
          ) : txQuery.data?.items.length ? (
            <div className="divide-y divide-border">
              {txQuery.data.items.slice(0, 5).map((tx) => (
                <Link
                  key={tx.transactionId}
                  href={`/transactions/${tx.transactionId}`}
                  className="flex items-center justify-between py-3 hover:bg-muted/30 px-2 rounded-lg"
                >
                  <div className="flex items-center gap-3">
                    <ReceiptText className="size-4 text-primary" />
                    <div>
                      <p className="text-sm font-medium">{tx.recipientDisplayName}</p>
                      <p className="text-xs text-muted-foreground">
                        {formatOperationLabel(tx.operation)} · {formatUtcToVnTime(tx.committedAt)}
                      </p>
                    </div>
                  </div>
                  <div className="text-right">
                    <p className="text-sm font-semibold tabular-nums">-{formatVnd(tx.totalVnd)}</p>
                    <Badge variant="outline" className="text-[10px]">
                      {tx.status}
                    </Badge>
                  </div>
                </Link>
              ))}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">
              Chưa có giao dịch nào được xác nhận trong phiên này.
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
