"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { AutopayMandateList } from "@/features/autopay/autopay-cards";
import { shieldClient } from "@/lib/api/client";
import { mapReasonToVietnamese } from "@/lib/api/errors";
import type { PolicyDecision } from "@/lib/api/types";
import { formatUtcToVnTime } from "@/lib/format";

const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export default function SecurityPage() {
  const [correlationInput, setCorrelationInput] = useState("");
  const [appliedCorrelationId, setAppliedCorrelationId] = useState("");
  const [decisionFilter, setDecisionFilter] = useState<"" | PolicyDecision>("");
  const [cursor, setCursor] = useState<string | undefined>(undefined);
  const [filterError, setFilterError] = useState<string | null>(null);

  const eventsQuery = useQuery({
    queryKey: [
      "securityEvents",
      {
        correlationId: appliedCorrelationId || null,
        decision: decisionFilter || null,
        cursor: cursor ?? null,
      },
    ],
    queryFn: () =>
      shieldClient.listSecurityEvents({
        cursor,
        correlationId: appliedCorrelationId || undefined,
        decision: decisionFilter || undefined,
      }),
  });

  function handleApplyFilter(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = correlationInput.trim();
    if (trimmed && !UUID_REGEX.test(trimmed)) {
      setFilterError("correlationId phải là UUID chuẩn.");
      return;
    }
    setFilterError(null);
    setCursor(undefined);
    setAppliedCorrelationId(trimmed.toLowerCase());
  }

  function handleClearFilters() {
    setCorrelationInput("");
    setAppliedCorrelationId("");
    setDecisionFilter("");
    setCursor(undefined);
    setFilterError(null);
  }

  return (
    <div className="max-w-3xl space-y-4">
      <Link href="/settings" className="inline-flex min-h-11 items-center gap-1 rounded-lg text-sm font-semibold text-accent hover:underline">
        <ChevronLeft className="size-4" aria-hidden="true" /> Cài đặt tài khoản
      </Link>
      <h1 className="text-2xl font-bold tracking-tight">Nhật ký an toàn</h1>
      <AutopayMandateList />
      <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <ShieldCheck className="size-5 text-foreground" />
          <CardTitle>Sự kiện AgentShield</CardTitle>
        </div>
        <CardDescription>
          Xem các lần kiểm tra an toàn của tài khoản này.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <form onSubmit={handleApplyFilter} className="flex flex-wrap items-end gap-2">
          <div className="w-full sm:min-w-[14rem] sm:flex-1">
            <label htmlFor="security-filter-correlation" className="text-xs font-medium text-muted-foreground">
              Lọc theo correlationId
            </label>
            <Input
              id="security-filter-correlation"
              data-testid="security-filter-correlation"
              value={correlationInput}
              onChange={(e) => setCorrelationInput(e.target.value)}
              placeholder="UUID correlationId..."
              className="mt-1"
            />
          </div>
          <div className="w-full sm:w-44">
            <label htmlFor="security-filter-decision" className="text-xs font-medium text-muted-foreground">
              Quyết định
            </label>
            <select
              id="security-filter-decision"
              data-testid="security-filter-decision"
              value={decisionFilter}
              onChange={(e) => {
                setDecisionFilter(e.target.value as "" | PolicyDecision);
                setCursor(undefined);
              }}
              className="mt-1 flex h-11 w-full rounded-[14px] border border-input bg-card px-3 py-2 text-base"
            >
              <option value="">Tất cả quyết định</option>
              <option value="ALLOW">ALLOW</option>
              <option value="BLOCK">BLOCK</option>
              <option value="REVIEW">REVIEW</option>
            </select>
          </div>
          <Button type="submit" size="sm" data-testid="security-filter-apply" className="min-h-11">
            Lọc
          </Button>
          {(appliedCorrelationId || decisionFilter || cursor) && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="security-filter-clear"
              className="min-h-11"
              onClick={handleClearFilters}
            >
              Xóa lọc
            </Button>
          )}
        </form>

        {filterError && (
          <p role="alert" className="text-xs text-destructive">
            {filterError}
          </p>
        )}

        {eventsQuery.isLoading ? (
          <p className="text-sm text-muted-foreground">Đang tải sự kiện...</p>
        ) : eventsQuery.isError && !eventsQuery.data ? (
          <div className="space-y-3">
            <p role="alert" className="text-sm text-destructive">{eventsQuery.error.message}</p>
            <Button variant="outline" onClick={() => void eventsQuery.refetch()}>Thử lại</Button>
          </div>
        ) : eventsQuery.data?.items.length ? (
          <>
            <div className="space-y-3">
              {eventsQuery.data.items.map((ev) => (
                <div key={ev.eventId} className="space-y-1 rounded-2xl border border-border p-3.5 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" className="font-mono text-xs">
                        {ev.source}
                      </Badge>
                      <span className="font-medium">{ev.action}</span>
                    </div>
                    <Badge variant={ev.decision === "BLOCK" ? "destructive" : "secondary"}>
                      {ev.decision ?? ev.confirmationStatus ?? "LOGGED"}
                    </Badge>
                  </div>
                  {ev.reasonCode && (
                    <p className="text-xs text-muted-foreground">
                      <span className="font-mono font-semibold">{ev.reasonCode}:</span>{" "}
                      {mapReasonToVietnamese(ev.reasonCode)}
                    </p>
                  )}
                  <div className="flex min-w-0 flex-wrap justify-between gap-1 break-all text-[11px] text-muted-foreground">
                    <span>correlationId: {ev.correlationId}</span>
                    <span>{formatUtcToVnTime(ev.createdAt)}</span>
                  </div>
                </div>
              ))}
            </div>

            {(cursor || eventsQuery.data.page.hasMore) && (
              <div className="flex items-center justify-between pt-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  data-testid="security-first-page-btn"
                  disabled={!cursor}
                  onClick={() => setCursor(undefined)}
                >
                  Về trang đầu
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  data-testid="security-next-page-btn"
                  disabled={!eventsQuery.data.page.hasMore || !eventsQuery.data.page.nextCursor}
                  onClick={() => {
                    if (eventsQuery.data?.page.nextCursor) {
                      setCursor(eventsQuery.data.page.nextCursor);
                    }
                  }}
                >
                  Trang tiếp theo
                </Button>
              </div>
            )}
          </>
        ) : (
          <p className="text-sm text-muted-foreground">Chưa có sự kiện bảo mật khớp bộ lọc trong phiên này.</p>
        )}
      </CardContent>
      </Card>
    </div>
  );
}
