"use client";

import {
  AlertTriangle,
  CheckCircle2,
  Clock3,
  Lock,
  TrendingUp,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { SpendingPlanView } from "@/lib/api/types";
import { formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

interface SpendingPlanCardProps {
  plan: SpendingPlanView;
  pendingStatusOverride?: boolean;
  seniorMode?: boolean;
}

export function SpendingPlanCard({
  plan,
  pendingStatusOverride = false,
  seniorMode = false,
}: SpendingPlanCardProps) {
  const scale = Math.max(plan.segments.totalScaleVnd, 1);
  const pct = (val: number) => `${Math.max(0, Math.min(100, Math.round((val / scale) * 100)))}%`;

  return (
    <Card
      data-testid="spending-plan-card"
      className={cn(
        "border-border bg-card",
        seniorMode && "border-2 border-foreground text-base"
      )}
    >
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Lock className="size-4 text-foreground" />
            <CardTitle className={cn("text-base", seniorMode && "text-lg")}>
              Kế hoạch chi tiêu
            </CardTitle>
          </div>
          <Badge variant={plan.shortfallVnd > 0 || plan.reserveExceedsBalance ? "destructive" : "secondary"}>
            {plan.reserveExceedsBalance
              ? "Khoản chừa vượt số dư"
              : plan.shortfallVnd > 0
                ? `Thiếu ${formatVnd(plan.shortfallVnd)}`
                : "Đủ cho các khoản dự kiến"}
          </Badge>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {/* 4-segment cashflow allocation bar */}
        <div className="space-y-2">
          <div
            data-testid="cashflow-4seg-bar"
            role="img"
            aria-label="Thanh phân bổ dòng tiền 4 đoạn"
            className="flex h-4 w-full overflow-hidden rounded-full border border-border bg-muted"
          >
            {plan.segments.reservedVnd > 0 && (
              <div
                style={{ width: pct(plan.segments.reservedVnd) }}
                className="bg-amber-500 transition-all"
                title={`${plan.reservedLabel}: ${formatVnd(plan.segments.reservedVnd)}`}
              />
            )}
            {plan.segments.paidSessionVnd > 0 && (
              <div
                style={{ width: pct(plan.segments.paidSessionVnd) }}
                className="bg-emerald-600 transition-all"
                title={`Đã thanh toán: ${formatVnd(plan.segments.paidSessionVnd)}`}
              />
            )}
            {plan.segments.plannedUnpaidVnd > 0 && (
              <div
                style={{ width: pct(plan.segments.plannedUnpaidVnd) }}
                className="bg-indigo-600 transition-all dark:bg-indigo-400"
                title={`Dự kiến chi: ${formatVnd(plan.segments.plannedUnpaidVnd)}`}
              />
            )}
            {plan.segments.projectedRemainingVnd > 0 && (
              <div
                style={{ width: pct(plan.segments.projectedRemainingVnd) }}
                className="bg-foreground/20 transition-all"
                title={`Còn có thể chi: ${formatVnd(plan.segments.projectedRemainingVnd)}`}
              />
            )}
          </div>

          <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
            <div className="rounded-lg border border-border/70 bg-muted/30 p-2">
              <div className="flex items-center gap-1.5 text-muted-foreground">
                <span className="inline-block size-2.5 rounded-full bg-amber-500" />
                <span>Chừa ({plan.reservedLabel})</span>
              </div>
              <p data-testid="plan-reserved-vnd" className="mt-0.5 font-bold tabular-nums">
                {formatVnd(plan.reservedVnd)}
              </p>
            </div>
            <div className="rounded-lg border border-border/70 bg-muted/30 p-2">
              <div className="flex items-center gap-1.5 text-muted-foreground">
                <span className="inline-block size-2.5 rounded-full bg-emerald-600" />
                <span>Đã thanh toán</span>
              </div>
              <p data-testid="plan-paid-vnd" className="mt-0.5 font-bold tabular-nums">
                {formatVnd(plan.paidSessionVnd)}
              </p>
            </div>
            <div className="rounded-lg border border-border/70 bg-muted/30 p-2">
              <div className="flex items-center gap-1.5 text-muted-foreground">
                <span className="inline-block size-2.5 rounded-full bg-indigo-600 dark:bg-indigo-400" />
                <span>Dự kiến chi</span>
              </div>
              <p data-testid="plan-planned-vnd" className="mt-0.5 font-bold tabular-nums">
                {formatVnd(plan.plannedUnpaidVnd)}
              </p>
            </div>
            <div className="rounded-lg border border-border/70 bg-muted/30 p-2">
              <div className="flex items-center gap-1.5 text-muted-foreground">
                <span className="inline-block size-2.5 rounded-full bg-foreground/25" />
                <span>Khả dụng sau chừa</span>
              </div>
              <p
                data-testid="plan-available-vnd"
                className="mt-0.5 font-bold tabular-nums text-foreground"
              >
                {formatVnd(plan.availableNowVnd)}
              </p>
            </div>
          </div>
        </div>

        {/* Bill comparison badge (UP-12) */}
        {plan.billComparison && plan.billComparison.previousAmountVnd != null && (
          <div
            data-testid="plan-bill-comparison"
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-muted/30 px-3 py-2 text-xs"
          >
            <div className="flex items-center gap-1.5">
              <TrendingUp className="size-3.5 text-amber-600 shrink-0" />
              <span>
                Hóa đơn điện kỳ {plan.billComparison.currentPeriodKey}:{" "}
                <strong>{formatVnd(plan.billComparison.currentAmountVnd)}</strong> (kỳ trước{" "}
                {formatVnd(plan.billComparison.previousAmountVnd)})
              </span>
            </div>
            <Badge variant="outline" className="font-mono">
              {plan.billComparison.deltaVnd >= 0 ? "+" : ""}
              {formatVnd(plan.billComparison.deltaVnd)} ({plan.billComparison.deltaPercentDisplay})
            </Badge>
          </div>
        )}

        {/* Itemized ledger-reconciled checklist (Icon + Text labels, never color-only) */}
        {plan.items.length > 0 && (
          <div className="space-y-1.5">
            {plan.items.map((item) => {
              const isPaid = item.status === "PAID";
              const isChecking = !isPaid && pendingStatusOverride && item.kind === "PAY_BILL";
              return (
                <div
                  key={item.itemId}
                  data-testid={`plan-item-${item.kind}`}
                  className="flex items-center justify-between gap-2 rounded-lg border border-border/70 px-3 py-2 text-xs"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    {isPaid ? (
                      <CheckCircle2 className="size-4 text-emerald-600 shrink-0" />
                    ) : isChecking ? (
                      <Clock3 className="size-4 text-amber-600 shrink-0" />
                    ) : (
                      <Clock3 className="size-4 text-indigo-600 shrink-0 dark:text-indigo-400" />
                    )}
                    <span className="font-medium truncate">{item.label}</span>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <span className="font-semibold tabular-nums">{formatVnd(item.amountVnd)}</span>
                    <Badge variant={isPaid ? "default" : "outline"} className="text-[10px]">
                      {isPaid ? "Đã thanh toán" : isChecking ? "Đang kiểm tra" : "Dự kiến"}
                    </Badge>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* Shortfall & deterministic rebalancing suggestions */}
        {(plan.shortfallVnd > 0 || plan.reserveExceedsBalance) && plan.suggestions.length > 0 && (
          <div
            data-testid="plan-shortfall-alert"
            className="rounded-lg border border-amber-400/70 bg-amber-50 p-3 text-xs text-amber-950 space-y-2 dark:bg-amber-950/30 dark:text-amber-100"
          >
            <p className="font-semibold flex items-center gap-1.5">
              <AlertTriangle className="size-4 shrink-0" />
              <span>
                {plan.reserveExceedsBalance
                  ? "Khoản chừa vượt quá số dư ví hiện tại"
                  : `Thiếu ${formatVnd(plan.shortfallVnd)} nếu thực hiện các khoản dự kiến`}
              </span>
            </p>
            <ul className="list-disc pl-4 space-y-1">
              {plan.suggestions.map((s, idx) => (
                <li key={idx}>{s}</li>
              ))}
            </ul>
          </div>
        )}

        {plan.shortfallVnd === 0 && !plan.reserveExceedsBalance && (
          <div className="flex items-center justify-between text-xs text-muted-foreground border-t border-border/60 pt-2">
            <span>Còn lại sau các khoản dự kiến</span>
            <span data-testid="plan-projected-remaining" className="font-bold tabular-nums text-foreground">
              {formatVnd(plan.projectedRemainingVnd)}
            </span>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
