"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, CalendarClock, Loader2, ShieldAlert, ShieldCheck, Zap } from "lucide-react";
import { useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { shieldClient } from "@/lib/api/client";
import { ShieldApiError } from "@/lib/api/errors";
import type {
  AutopayProposal,
  MandateCheck,
  MandateExecution,
  StandingMandateView,
} from "@/lib/api/types";
import { formatUtcToVnTime, formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

export const AUTOPAY_QUERY_KEY = ["autopayMandates"] as const;

const NOT_COVERED_TEXT: Record<string, string> = {
  STANDING_MANDATE_LIMIT_EXCEEDED: "Hóa đơn vượt hạn mức bạn đã ủy quyền.",
  STANDING_MANDATE_EXPIRED: "Ủy quyền tự trả đã hết hạn.",
  STANDING_MANDATE_REVOKED: "Ủy quyền tự trả đã bị thu hồi.",
  STANDING_MANDATE_SCOPE_MISMATCH: "Giao dịch nằm ngoài phạm vi ủy quyền.",
  STANDING_MANDATE_INVALID: "Ủy quyền không vượt qua kiểm tra toàn vẹn của AgentShield.",
  RISK_SIGNAL_REQUIRES_PIN:
    "Lượt yêu cầu có dấu hiệu thúc ép hoặc nội dung không tin cậy, nên AgentShield yêu cầu bạn tự xác nhận.",
  MERCHANT_UNVERIFIED: "Nhà cung cấp chưa được xác minh.",
  INSUFFICIENT_FUNDS: "Số dư ví không đủ.",
};

/** Trusted Autopay Card: the only way to grant a standing mandate (Trusted UI + demo PIN). */
export function AutopaySetupCard({
  proposal,
  seniorMode,
}: {
  proposal: AutopayProposal;
  seniorMode: boolean;
}) {
  const queryClient = useQueryClient();
  const [pin, setPin] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<StandingMandateView | null>(null);
  const idempotencyKey = useRef<string>(crypto.randomUUID());

  const createMutation = useMutation({
    mutationFn: (demoPin: string) =>
      shieldClient.createAutopayMandate(idempotencyKey.current, {
        merchantId: proposal.merchantId,
        billType: "ELECTRICITY",
        maxAmountVnd: proposal.maxAmountVnd,
        demoPin,
      }),
    onSuccess: (view) => {
      setCreated(view);
      setPin("");
      setError(null);
      void queryClient.invalidateQueries({ queryKey: AUTOPAY_QUERY_KEY });
      void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
    },
    onError: (err) => {
      setPin("");
      setError(err instanceof Error ? err.message : "Không thể tạo ủy quyền.");
      if (err instanceof ShieldApiError && err.code === "IDEMPOTENCY_CONFLICT") {
        idempotencyKey.current = crypto.randomUUID();
      }
    },
  });

  return (
    <Card data-testid="autopay-setup-card" className="rounded-[24px] border-2 border-primary/40">
      <CardHeader className="pb-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-2 text-base">
            <CalendarClock className="size-5" aria-hidden="true" />
            Ủy quyền tự trả hóa đơn điện
          </CardTitle>
          <Badge variant="outline" className="gap-1">
            <ShieldCheck className="size-3.5" aria-hidden="true" /> Thẻ tin cậy
          </Badge>
        </div>
      </CardHeader>
      <CardContent className={cn("space-y-3 text-sm", seniorMode && "text-base")}>
        <dl className="divide-y divide-border/70 rounded-2xl bg-muted/60 px-3.5 ring-1 ring-border/70">
          <div className="flex justify-between gap-3 py-2">
            <dt className="text-muted-foreground">Nhà cung cấp</dt>
            <dd className="text-right font-medium">{proposal.merchantName}</dd>
          </div>
          <div className="flex justify-between gap-3 py-2">
            <dt className="text-muted-foreground">Phạm vi</dt>
            <dd className="text-right font-medium">Chỉ hóa đơn điện, mỗi hóa đơn một lần</dd>
          </div>
          <div className="flex justify-between gap-3 py-2">
            <dt className="text-muted-foreground">Hạn mức mỗi hóa đơn</dt>
            <dd data-testid="autopay-cap" className="text-right font-bold tabular-nums">
              {formatVnd(proposal.maxAmountVnd)}
            </dd>
          </div>
        </dl>
        <p className="text-xs leading-relaxed text-muted-foreground">
          Khi bạn yêu cầu trả tiền điện trong hội thoại và hóa đơn nằm trong hạn mức này, S.H.I.E.L.D sẽ
          trả ngay không cần PIN. Chuyển tiền cho người khác, mua vé và mọi khoản vượt hạn mức vẫn luôn cần
          PIN. Bạn có thể thu hồi bất kỳ lúc nào.
        </p>
        {created ? (
          <p data-testid="autopay-created" role="status"
            className="flex items-center gap-2 rounded-xl bg-success/12 p-3 font-medium text-success">
            <BadgeCheck className="size-4" aria-hidden="true" />
            Đã bật ủy quyền đến {formatUtcToVnTime(created.expiresAt)}.
          </p>
        ) : (
          <form
            className="space-y-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (!/^[0-9]{6}$/.test(pin) || createMutation.isPending) {
                setError("Mã PIN gồm đúng 6 chữ số.");
                return;
              }
              createMutation.mutate(pin);
            }}
          >
            <label htmlFor={`autopay-pin-${proposal.merchantId}`} className="text-xs font-medium">
              Nhập mã PIN để cấp ủy quyền
            </label>
            <div className="flex gap-2">
              <Input
                id={`autopay-pin-${proposal.merchantId}`}
                data-testid="autopay-pin-input"
                type="password"
                inputMode="numeric"
                pattern="[0-9]{6}"
                maxLength={6}
                autoComplete="off"
                value={pin}
                onChange={(e) => setPin(e.target.value.replace(/\D/g, ""))}
                placeholder="••••••"
                className="min-h-11 font-mono tracking-widest"
              />
              <Button type="submit" data-testid="autopay-confirm-btn" className="min-h-11"
                disabled={createMutation.isPending}>
                {createMutation.isPending ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : null}
                Cấp ủy quyền
              </Button>
            </div>
            {error && (
              <p role="alert" data-testid="autopay-error" className="text-xs text-destructive">{error}</p>
            )}
          </form>
        )}
      </CardContent>
    </Card>
  );
}

/** Shown when the backend executed a bill payment inside a standing mandate (no PIN). */
export function MandateExecutionBadge({ execution }: { execution: MandateExecution }) {
  const queryClient = useQueryClient();
  const [revoked, setRevoked] = useState(false);
  const revoke = useMutation({
    mutationFn: () => shieldClient.revokeAutopayMandate(execution.standingMandateId),
    onSuccess: () => {
      setRevoked(true);
      void queryClient.invalidateQueries({ queryKey: AUTOPAY_QUERY_KEY });
    },
  });
  return (
    <div data-testid="mandate-execution-badge"
      className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-success/10 p-3 text-sm ring-1 ring-success/30">
      <span className="flex items-center gap-2 font-medium text-success">
        <Zap className="size-4" aria-hidden="true" />
        Trả theo ủy quyền · tối đa {formatVnd(execution.maxAmountVnd)}/hóa đơn
      </span>
      {revoked ? (
        <span className="text-xs text-muted-foreground">Đã thu hồi ủy quyền</span>
      ) : (
        <Button type="button" variant="outline" size="sm" data-testid="mandate-revoke-btn"
          disabled={revoke.isPending} onClick={() => revoke.mutate()}>
          Thu hồi ủy quyền
        </Button>
      )}
    </div>
  );
}

/** Explains why a covered-looking bill still needs the PIN (fail-safe path). */
export function MandateCheckBanner({ check }: { check: MandateCheck }) {
  return (
    <div data-testid="mandate-check-banner" data-reason={check.reasonCode} role="note"
      className="flex gap-2 rounded-2xl border border-amber-500/50 bg-amber-500/10 p-3 text-sm">
      <ShieldAlert className="mt-0.5 size-4 shrink-0 text-amber-700 dark:text-amber-300" aria-hidden="true" />
      <p>
        <span className="font-semibold">Chưa trả tự động. </span>
        {NOT_COVERED_TEXT[check.reasonCode] ?? "Chưa đủ điều kiện kiểm tra tự động."}
        {typeof check.maxAmountVnd === "number" ? ` (hạn mức ủy quyền ${formatVnd(check.maxAmountVnd)})` : ""}
        {" "}Hãy tự kiểm tra và xác nhận bằng PIN.
      </p>
    </div>
  );
}

const STATUS_LABEL: Record<StandingMandateView["status"], string> = {
  ACTIVE: "Đang hiệu lực",
  REVOKED: "Đã thu hồi",
  EXPIRED: "Đã hết hạn",
};

/** Settings list of standing mandates with one-tap revoke. */
export function AutopayMandateList() {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: AUTOPAY_QUERY_KEY,
    queryFn: ({ signal }) => shieldClient.listAutopayMandates(signal),
  });
  const revoke = useMutation({
    mutationFn: (id: string) => shieldClient.revokeAutopayMandate(id),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: AUTOPAY_QUERY_KEY }),
  });
  const items = query.data?.items ?? [];

  return (
    <Card data-testid="autopay-mandate-list" className="rounded-[24px]">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg">
          <CalendarClock className="size-5" aria-hidden="true" />
          Ủy quyền tự trả hóa đơn
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {query.isLoading ? (
          <p className="text-muted-foreground">Đang tải…</p>
        ) : items.length === 0 ? (
          <p className="text-muted-foreground">
            Chưa có ủy quyền nào. Bạn có thể nói với Trợ lý: “Tự trả tiền điện nếu không quá 1 triệu”.
          </p>
        ) : (
          items.map((m) => (
            <div key={m.standingMandateId} data-testid="autopay-mandate-row" data-status={m.status}
              className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-muted/60 p-3 ring-1 ring-border/70">
              <div className="min-w-0">
                <p className="font-medium">{m.merchantName}</p>
                <p className="text-xs text-muted-foreground">
                  Tối đa {formatVnd(m.maxAmountVnd)}/hóa đơn · hết hạn {formatUtcToVnTime(m.expiresAt)}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <Badge variant={m.status === "ACTIVE" ? "default" : "outline"}>{STATUS_LABEL[m.status]}</Badge>
                {m.status === "ACTIVE" && (
                  <Button type="button" size="sm" variant="outline" data-testid="autopay-revoke-btn"
                    disabled={revoke.isPending} onClick={() => revoke.mutate(m.standingMandateId)}>
                    Thu hồi
                  </Button>
                )}
              </div>
            </div>
          ))
        )}
      </CardContent>
    </Card>
  );
}
