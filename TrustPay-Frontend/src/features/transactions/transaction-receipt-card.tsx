import { CircleCheck } from "lucide-react";
import type { ReactNode } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { ReceiptDto } from "@/lib/api/types";
import { formatOperationLabel, formatUtcToVnTime, formatVnd } from "@/lib/format";

function ReceiptDetail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)] gap-2 py-2.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words text-right font-medium">{children}</dd>
    </div>
  );
}

export function TransactionReceiptCard({ receipt }: { receipt: ReceiptDto }) {
  const details = receipt.operationDetails;
  const isBill = receipt.operation === "PAY_BILL" && "periodKey" in details;
  const isCinema = receipt.operation === "CINEMA_CHECKOUT" && "items" in details;

  return (
    <Card data-testid="receipt-card" className="rounded-[24px]">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-lg font-semibold">Biên nhận giao dịch</CardTitle>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-success/12 px-2.5 py-1.5 text-xs font-semibold text-success">
            <CircleCheck className="size-4" aria-hidden="true" /> Hoàn tất
          </span>
        </div>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <div className="rounded-2xl bg-muted p-4 ring-1 ring-border/70">
          <p className="font-medium text-muted-foreground">{formatOperationLabel(receipt.operation)}</p>
          <p className="mt-1 break-words text-2xl font-bold tracking-tight tabular-nums">{formatVnd(receipt.totalVnd)}</p>
        </div>
        <dl className="divide-y divide-border/80">
          <ReceiptDetail label="Thời điểm">{formatUtcToVnTime(receipt.committedAt)}</ReceiptDetail>
          <ReceiptDetail label={receipt.recipient.type === "MERCHANT" ? "Đơn vị thụ hưởng" : "Người nhận"}>
            {receipt.recipient.displayName}{receipt.recipient.maskedAccount ? ` (${receipt.recipient.maskedAccount})` : ""}
          </ReceiptDetail>
          <ReceiptDetail label="Nguồn tiền">{receipt.source.displayName}</ReceiptDetail>
          <ReceiptDetail label="Phí giao dịch">{formatVnd(receipt.feeVnd)}</ReceiptDetail>
          {isBill && <ReceiptDetail label="Kỳ hóa đơn">{details.periodKey}</ReceiptDetail>}
          <ReceiptDetail label="Ghi chú">{receipt.note || "—"}</ReceiptDetail>
          <ReceiptDetail label="Mã giao dịch"><span className="break-all">{receipt.transactionId}</span></ReceiptDetail>
        </dl>
        {isCinema && details.items.length > 0 && (
          <div className="space-y-2 rounded-[16px] bg-muted p-3 text-sm">
            <p className="font-semibold">Chi tiết vé và combo</p>
            {details.items.map((item) => (
              <div key={item.itemId} className="flex flex-wrap justify-between gap-x-2 gap-y-1">
                <span className="break-all">{item.displayName} × {item.quantity} ({formatVnd(item.unitPriceVnd)})</span>
                <span className="font-medium tabular-nums">{formatVnd(item.lineTotalVnd)}</span>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
