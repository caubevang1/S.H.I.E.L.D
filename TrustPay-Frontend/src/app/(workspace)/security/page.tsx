"use client";

import { useQuery } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { trustPayClient } from "@/lib/api/client";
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
      trustPayClient.listSecurityEvents({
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
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <ShieldCheck className="size-5 text-accent" />
          <CardTitle>AgentShield — Dòng thời gian kiểm soát bảo mật</CardTitle>
        </div>
        <CardDescription>
          Audit log đã được lọc theo phiên. Không bao gồm PIN, token, raw prompt hay audio.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <form onSubmit={handleApplyFilter} className="flex flex-wrap items-end gap-2">
          <div className="flex-1 min-w-[220px]">
            <label htmlFor="security-filter-correlation" className="text-xs font-medium text-muted-foreground">
              Lọc theo correlationId
            </label>
            <Input
              id="security-filter-correlation"
              data-testid="security-filter-correlation"
              value={correlationInput}
              onChange={(e) => setCorrelationInput(e.target.value)}
              placeholder="UUID correlationId..."
              className="mt-1 font-mono text-xs"
            />
          </div>
          <div className="w-44">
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
              className="mt-1 flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm"
            >
              <option value="">Tất cả quyết định</option>
              <option value="ALLOW">ALLOW</option>
              <option value="BLOCK">BLOCK</option>
              <option value="REVIEW">REVIEW</option>
            </select>
          </div>
          <Button type="submit" size="sm" data-testid="security-filter-apply" className="h-9">
            Lọc
          </Button>
          {(appliedCorrelationId || decisionFilter || cursor) && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="security-filter-clear"
              className="h-9"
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
        ) : eventsQuery.data?.items.length ? (
          <>
            <div className="space-y-3">
              {eventsQuery.data.items.map((ev) => (
                <div key={ev.eventId} className="rounded-xl border border-border p-3 text-sm space-y-1">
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
                  <div className="flex flex-wrap justify-between text-[11px] font-mono text-muted-foreground">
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
  );
}
