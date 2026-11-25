"use client";

import { AlertTriangle, ChevronDown, Pencil, ShieldCheck } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { RiskFrictionBanner } from "@/features/shield/risk-friction-banner";
import type { DraftData } from "@/lib/api/types";
import { formatOperationLabel, formatUtcToVnTime, formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

const DRAFT_STATUS_LABELS: Record<DraftData["status"], string> = {
  AWAITING_CONFIRMATION: "Chờ xác nhận",
  SUCCEEDED: "Hoàn tất",
  CANCELLED: "Đã hủy",
  EXPIRED: "Đã hết hạn",
};

interface DraftReviewProps {
  draft?: DraftData;
  loading: boolean;
  loadError?: string;
  actionError: string | null;
  recoveryPending: boolean;
  recoveryTarget: string | null;
  cancelPending: boolean;
  confirmDisabled: boolean;
  reserveAccepted: boolean;
  seniorMode: boolean;
  revealActions: boolean;
  onReload: () => void;
  onEdit: (draft: DraftData) => void;
  onCancel: () => void;
  onConfirm: () => void;
  onAcceptReserve: (accepted: boolean) => void;
  onInspect: (correlationId: string) => void;
}

function Detail({ label, dark = false, children }: { label: string; dark?: boolean; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)] gap-2 py-2">
      <dt className={dark ? "text-hero-muted" : "text-muted-foreground"}>{label}</dt>
      <dd className={cn("min-w-0 break-words text-right font-medium", dark && "text-white")}>{children}</dd>
    </div>
  );
}

export function DraftReview({
  draft, loading, loadError, actionError, recoveryPending, recoveryTarget, cancelPending, confirmDisabled,
  reserveAccepted, seniorMode, revealActions, onReload, onEdit, onCancel, onConfirm, onAcceptReserve, onInspect,
}: DraftReviewProps) {
  const confirmButton = useRef<HTMLButtonElement>(null);
  const revealedDraft = useRef<string | null>(null);
  const draftToReveal = revealActions && !confirmDisabled && !loadError &&
    !draft?.riskSignals?.length && !draft?.planImpact?.exceedsAvailableAfterReserve ? draft?.draftId : null;

  useEffect(() => {
    if (!draftToReveal || revealedDraft.current === draftToReveal) return;
    const frame = requestAnimationFrame(() => {
      const button = confirmButton.current;
      if (!button) return;
      revealedDraft.current = draftToReveal;
      button.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
    return () => cancelAnimationFrame(frame);
  }, [draftToReveal]);

  return (
    <Card id="review-transaction" tabIndex={-1} data-testid="trusted-draft-card"
      className={cn("scroll-mt-4 rounded-[22px] border-t-4 border-t-primary", seniorMode && "ring-2 ring-primary/60")}>
      <CardHeader className="flex flex-wrap items-center justify-between gap-2">
        <CardTitle className={cn("text-lg font-semibold", seniorMode && "text-xl")}>Xem lại giao dịch</CardTitle>
        {draft && (
          <Badge data-testid="draft-version-badge" data-version={draft.version} variant="secondary">
            {DRAFT_STATUS_LABELS[draft.status]}
          </Badge>
        )}
      </CardHeader>
      <CardContent>
        {loading ? <p role="status" className="text-sm text-muted-foreground">Đang tải giao dịch…</p> : null}
        {loadError && (
          <div className="space-y-3">
            <p role="alert" className="text-sm text-destructive">{loadError}</p>
            <Button variant="outline" onClick={onReload}>Thử lại</Button>
          </div>
        )}
        {draft && !loadError && (
          <div className={cn("space-y-4 text-sm", seniorMode && "text-base")}>
            <div className="hero-card-surface rounded-2xl p-4">
              <div className="flex flex-wrap justify-between gap-x-4 gap-y-3">
                <div className="min-w-0">
                  <p className="text-xs font-medium text-hero-muted">{formatOperationLabel(draft.operation)}</p>
                  <p className="mt-1 break-words text-base font-semibold text-white">{draft.recipient.displayName}</p>
                  {draft.recipient.maskedAccount && <p className="break-words text-xs text-hero-muted">{draft.recipient.maskedAccount}</p>}
                </div>
                <div className="min-w-0 sm:ml-auto sm:text-right">
                  <p className="text-xs font-medium text-hero-muted">Tổng tiền</p>
                  <p data-testid="draft-total-vnd" className="mt-1 break-words text-2xl leading-none font-bold tracking-tight text-white tabular-nums">
                    {formatVnd(draft.totalVnd)}
                  </p>
                  <p className="mt-1 text-xs text-hero-muted">Phí {formatVnd(draft.feeVnd)}</p>
                </div>
              </div>
              {draft.operation === "PAY_BILL" && "periodKey" in draft.operationDetails && (
                <dl className="mt-3 border-t border-white/15 pt-1">
                  <Detail label="Kỳ hóa đơn" dark><span data-testid="draft-period-key">{draft.operationDetails.periodKey}</span></Detail>
                </dl>
              )}
            </div>
            {draft.operation === "CINEMA_CHECKOUT" && "items" in draft.operationDetails && draft.operationDetails.items.length > 0 && (
              <div data-testid="draft-cart-items" className="space-y-2 rounded-[16px] bg-muted p-3 text-sm">
                <p className="font-semibold">Chi tiết vé và combo</p>
                {draft.operationDetails.items.map((item) => (
                  <div key={item.itemId} className="flex flex-wrap justify-between gap-x-2 gap-y-1">
                    <span className="break-all">{item.displayName} × {item.quantity} ({formatVnd(item.unitPriceVnd)})</span>
                    <span className="font-medium tabular-nums">{formatVnd(item.lineTotalVnd)}</span>
                  </div>
                ))}
              </div>
            )}
            {draft.riskSignals?.length ? <RiskFrictionBanner signals={draft.riskSignals} seniorMode={seniorMode} /> : null}
            {draft.status === "AWAITING_CONFIRMATION" && draft.planImpact?.exceedsAvailableAfterReserve && (
              <div data-testid="plan-guardrail-banner" role="alert" className="space-y-3 rounded-[18px] bg-warning/10 p-3.5 text-warning">
                <div className="flex items-start gap-2">
                  <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                  <div className="min-w-0 space-y-1 break-words">
                    <p className="font-semibold">Giao dịch dùng vào khoản đã chừa</p>
                    <p>
                      Giao dịch sẽ dùng <strong>{formatVnd(draft.planImpact.reserveBreachVnd)}</strong> từ khoản {draft.planImpact.reservedLabel}.
                      Số tiền khả dụng là <strong>{formatVnd(draft.planImpact.availableAfterReserveVnd)}</strong>.
                    </p>
                  </div>
                </div>
                <Button type="button" variant="outline" data-testid="plan-guardrail-edit-btn" onClick={() => onEdit(draft)}>
                  <Pencil aria-hidden="true" /> Sửa số tiền
                </Button>
                <label className="flex min-h-11 items-center gap-2 rounded-xl bg-card px-3 py-2 text-foreground">
                  <input type="checkbox" className="size-5 shrink-0 accent-accent"
                    data-testid="plan-breach-ack-checkbox" checked={reserveAccepted}
                    onChange={(event) => onAcceptReserve(event.target.checked)} />
                  <span>Tôi hiểu khoản này dùng vào tiền đã chừa</span>
                </label>
              </div>
            )}
            {actionError && <p role="alert" data-testid="draft-action-error" className="text-sm text-destructive">{actionError}</p>}
            {draft.status === "AWAITING_CONFIRMATION" && (
              <div className="space-y-2">
                {recoveryPending && (
                  <div className="rounded-xl bg-warning/10 p-3 text-sm text-warning">
                    <p data-testid="confirm-blocked-by-recovery">Hãy chờ kết quả của lần xác nhận trước.</p>
                    {recoveryTarget && (
                      <a href={`#${recoveryTarget}`} className="inline-flex min-h-11 items-center font-semibold underline">
                        Xem trạng thái giao dịch trước
                      </a>
                    )}
                  </div>
                )}
                <Button ref={confirmButton} type="button" data-testid="open-pin-dialog-btn"
                  className="min-h-12 w-full scroll-mb-[calc(var(--tab-bar-height)+var(--assistant-dock-height,6rem)+0.75rem)] md:scroll-mb-3" disabled={confirmDisabled} onClick={onConfirm}>
                  Xác nhận giao dịch
                </Button>
                <div className="grid grid-cols-2 gap-2">
                  <Button type="button" variant="outline" data-testid="edit-draft-btn" onClick={() => onEdit(draft)}>
                    <Pencil aria-hidden="true" /> Sửa
                  </Button>
                  <Button type="button" variant="ghost" data-testid="cancel-draft-btn"
                    className="text-destructive" disabled={cancelPending} onClick={onCancel}>
                    Hủy
                  </Button>
                </div>
              </div>
            )}
            <div className="divide-y divide-border/80 border-t border-border/80">
              <details className="group">
                <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-2 rounded-lg font-medium [&::-webkit-details-marker]:hidden">
                  Chi tiết giao dịch
                  <ChevronDown aria-hidden="true" className="size-4 group-open:rotate-180" />
                </summary>
                <dl className="divide-y divide-border/80">
                  <Detail label="Ví nguồn">{draft.source.displayName}</Detail>
                  <Detail label="Số tiền">{formatVnd(draft.amountVnd)}</Detail>
                  <Detail label="Ghi chú">{draft.note || "—"}</Detail>
                  <Detail label="Hết hạn">{formatUtcToVnTime(draft.expiresAt)}</Detail>
                </dl>
              </details>
              <Button type="button" variant="ghost" data-testid="draft-glassbox-btn"
                className="justify-start px-1 text-muted-foreground hover:text-foreground" onClick={() => onInspect(draft.correlationId)}>
                <ShieldCheck className="text-foreground" aria-hidden="true" />
                Chi tiết bảo vệ
              </Button>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
