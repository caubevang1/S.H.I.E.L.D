"use client";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { ReceiptDto } from "@/lib/api/types";
import { formatOperationLabel, formatUtcToVnTime, formatVnd } from "@/lib/format";

export function TransactionReceiptCard({ receipt }: { receipt: ReceiptDto }) {
  const details = receipt.operationDetails;
  const isBill = receipt.operation === "PAY_BILL" && "periodKey" in details;
  const isCinema = receipt.operation === "CINEMA_CHECKOUT" && "items" in details;

  return (
    <Card data-testid="receipt-card" className="border-accent/50">
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="text-lg text-accent">Biên nhận giao dịch (Đã commit)</CardTitle>
          <Badge className="bg-accent text-accent-foreground">{receipt.status}</Badge>
        </div>
        <CardDescription>
          {formatOperationLabel(receipt.operation)} · Thời điểm: {formatUtcToVnTime(receipt.committedAt)}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <div className="flex items-baseline justify-between border-b border-border pb-3">
          <span className="text-muted-foreground">Tổng số tiền</span>
          <span className="text-2xl font-bold tabular-nums text-primary">
            {formatVnd(receipt.totalVnd)}
          </span>
        </div>
        <div className="grid grid-cols-2 gap-2 text-xs">
          <span className="text-muted-foreground">Nguồn tiền</span>
          <span className="text-right font-medium">{receipt.source.displayName}</span>
          <span className="text-muted-foreground">Người nhận / Đơn vị</span>
          <span className="text-right font-medium">
            {receipt.recipient.displayName}
            {receipt.recipient.maskedAccount ? ` (${receipt.recipient.maskedAccount})` : ""}
          </span>
          {isBill && (
            <>
              <span className="text-muted-foreground">Kỳ hóa đơn</span>
              <span className="text-right font-mono font-medium">{details.periodKey}</span>
            </>
          )}
          <span className="text-muted-foreground">Phí giao dịch</span>
          <span className="text-right font-medium">{formatVnd(receipt.feeVnd)}</span>
          <span className="text-muted-foreground">Ghi chú</span>
          <span className="text-right">{receipt.note || "—"}</span>
          <span className="text-muted-foreground">Mã giao dịch</span>
          <span className="text-right font-mono">{receipt.transactionId}</span>
          <span className="text-muted-foreground">Correlation ID</span>
          <span className="text-right font-mono">{receipt.correlationId}</span>
        </div>
        {isCinema && details.items.length > 0 && (
          <div className="rounded-lg border border-border/70 bg-muted/30 p-2.5 space-y-1.5 text-xs">
            <p className="font-medium text-muted-foreground">Chi tiết vé / combo</p>
            {details.items.map((item) => (
              <div key={item.itemId} className="flex items-center justify-between gap-2">
                <span>
                  {item.displayName} × {item.quantity} ({formatVnd(item.unitPriceVnd)})
                </span>
                <span className="font-medium tabular-nums">{formatVnd(item.lineTotalVnd)}</span>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
