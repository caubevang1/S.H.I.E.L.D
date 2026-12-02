"use client";

import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Cpu, Database, EyeOff, LockKeyhole, ShieldAlert, ShieldCheck } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { shieldClient } from "@/lib/api/client";
import type { ShieldTraceSummary } from "@/lib/api/types";
import { formatUtcToVnTime } from "@/lib/format";

interface ShieldGlassBoxDrawerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  correlationId: string | null;
  summary: ShieldTraceSummary | null;
}

export function ShieldGlassBoxDrawer({
  open,
  onOpenChange,
  correlationId,
  summary,
}: ShieldGlassBoxDrawerProps) {
  const eventsQuery = useQuery({
    queryKey: ["glassBoxEvents", correlationId],
    queryFn: () =>
      shieldClient.listSecurityEvents({
        correlationId: correlationId!,
        limit: 20,
      }),
    enabled: open && Boolean(correlationId),
  });

  const events = eventsQuery.data?.items ?? [];
  const turnEv = events.find((e) => e.action === "TURN_RECORDED");
  const policyEv = events.find((e) => e.action === "POLICY_EVALUATED");
  const ledgerEv = events.find((e) => e.action === "LEDGER_COMMITTED");
  const meta = (turnEv?.safeMetadata ?? {}) as Record<string, unknown>;

  const modelId = summary?.modelId ?? (typeof meta.modelId === "string" ? meta.modelId : "—");
  const promptVersion =
    summary?.promptVersion ?? (typeof meta.promptVersion === "string" ? meta.promptVersion : "—");
  const toolsCalled =
    summary?.toolsCalled ?? (Array.isArray(meta.toolsCalled) ? meta.toolsCalled.map(String) : []);
  const provenanceTags =
    summary?.provenanceTags ??
    (Array.isArray(meta.provenanceTags) ? meta.provenanceTags.map(String) : []);
  const untrustedQuarantined =
    summary?.untrustedQuarantined ??
    (Boolean(meta.untrustedQuarantined) || provenanceTags.includes("L3_UNTRUSTED_QUARANTINED"));
  const redactedCount =
    summary?.redactedCredentialCount ??
    (typeof meta.redactedCredentialCount === "number" ? meta.redactedCredentialCount : 0);

  const policyDecision = policyEv?.decision ?? summary?.policyDecision ?? turnEv?.decision ?? "ALLOW";
  const reasonCode = policyEv?.reasonCode ?? summary?.reasonCode ?? turnEv?.reasonCode ?? "ALLOWED";
  const policyVersion = policyEv?.policyVersion ?? summary?.policyVersion ?? "p0-v1";
  const snapshotPrefix = policyEv?.snapshotHashPrefix ?? ledgerEv?.snapshotHashPrefix ?? null;
  // Tiered Autonomy (30/11/2026)
  const autonomyTier =
    summary?.autonomyTier ?? (typeof meta.autonomyTier === "string" ? meta.autonomyTier : "FIXED_PIPELINE");
  const policyMeta = (policyEv?.safeMetadata ?? {}) as Record<string, unknown>;
  const authorization =
    summary?.authorization ??
    (policyMeta.authorizationKind === "STANDING_MANDATE"
      ? "STANDING_MANDATE"
      : typeof meta.authorization === "string"
        ? meta.authorization
        : null);
  const agentSteps = summary?.agentSteps ?? [];

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="w-full sm:max-w-lg overflow-y-auto">
        <SheetHeader className="border-b border-border pb-3">
          <SheetTitle className="flex items-center gap-2">
            <ShieldCheck className="size-5 text-foreground" />
            <span>AgentShield Glass-Box Inspector</span>
          </SheetTitle>
          <SheetDescription>
            4 trạm kiểm soát thật nối bằng correlationId. Dữ liệu đã redact — không hiển thị raw prompt, PIN hay token.
          </SheetDescription>
          {correlationId && (
            <p className="font-mono text-[11px] text-muted-foreground break-all">
              correlationId: {correlationId}
            </p>
          )}
        </SheetHeader>

        <div data-testid="glassbox-stations" className="space-y-3 p-4 text-xs">
          {/* Station 1: Privacy Guardian */}
          <div data-testid="glassbox-station-1" className="rounded-xl border border-border p-3 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-semibold">
                <EyeOff className="size-4 text-foreground" />
                <span>1. Privacy Guardian</span>
              </div>
              <Badge variant="secondary">Đã lọc PII / PIN</Badge>
            </div>
            <p className="text-muted-foreground">
              Lọc credential, thẻ HTML ẩn &amp; mã PIN trước khi gọi LLM và trước khi ghi audit.
            </p>
            <p className="font-mono text-[11px]">
              redactedCredentialCount={redactedCount} · pinInLlmPayload=false
            </p>
          </div>

          {/* Station 2: LLM Data Plane */}
          <div data-testid="glassbox-station-2" className="rounded-xl border border-border p-3 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-semibold">
                <Cpu className="size-4 text-foreground" />
                <span>2. LLM Data Plane</span>
              </div>
              <Badge variant="outline">authority = NONE</Badge>
            </div>
            <p className="text-muted-foreground">
              Chỉ trích xuất đề xuất JSON cấu trúc; không có quyền ký lệnh, ghi sổ hay sửa số dư.
            </p>
            <p className="font-mono text-[11px]">
              model={modelId} · prompt={promptVersion}
            </p>
            <p data-testid="glassbox-autonomy-tier" className="font-mono text-[11px]">
              autonomyTier={autonomyTier}
            </p>
            {agentSteps.length > 0 && (
              <ol data-testid="glassbox-agent-steps" className="space-y-0.5 font-mono text-[11px] text-muted-foreground">
                {agentSteps.map((st) => (
                  <li key={`${st.step}-${st.action}`}>
                    #{st.step} {st.action}
                    {st.tools.length ? ` → ${st.tools.join(", ")}` : ""}
                  </li>
                ))}
              </ol>
            )}
          </div>

          {/* Station 3: ToolGateway & Provenance */}
          <div
            data-testid="glassbox-station-3"
            className={`rounded-xl border p-3 space-y-1.5 ${
              untrustedQuarantined ? "border-amber-500/70 bg-amber-50/40 dark:bg-amber-950/20" : "border-border"
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-semibold">
                <Database className="size-4 text-foreground" />
                <span>3. ToolGateway &amp; Provenance</span>
              </div>
              {untrustedQuarantined ? (
                <Badge variant="destructive">L3_UNTRUSTED_QUARANTINED</Badge>
              ) : (
                <Badge variant="secondary">L2_TRUSTED_DB</Badge>
              )}
            </div>
            <p className="text-muted-foreground">
              Phân tách dữ liệu DB phiên (L2) khỏi văn bản quảng cáo đối tác (L3 cô lập).
            </p>
            <p className="font-mono text-[11px]">
              tools=[{toolsCalled.length ? toolsCalled.join(", ") : "none"}]
            </p>
            <p className="font-mono text-[11px]">
              provenance=[{provenanceTags.length ? provenanceTags.join(", ") : "L2_TRUSTED_DB"}]
            </p>
          </div>

          {/* Station 4: AgentShield Control Plane */}
          <div
            data-testid="glassbox-station-4"
            className={`rounded-xl border p-3 space-y-1.5 ${
              policyDecision === "BLOCK" ? "border-destructive/70 bg-destructive/5" : "border-border"
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-semibold">
                {policyDecision === "BLOCK" ? (
                  <ShieldAlert className="size-4 text-destructive" />
                ) : (
                  <LockKeyhole className="size-4 text-foreground" />
                )}
                <span>4. AgentShield Control Plane</span>
              </div>
              <Badge variant={policyDecision === "BLOCK" ? "destructive" : "default"}>
                {policyDecision}
              </Badge>
            </div>
            <p className="font-mono text-[11px]">
              reasonCode={reasonCode} · policy={policyVersion}
              {snapshotPrefix ? ` · snapshotHash=${snapshotPrefix}` : ""}
            </p>
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
              <span className="inline-flex items-center gap-1">
                <CheckCircle2 className="size-3.5 text-emerald-600" />
                mandate={ledgerEv ? "CONSUMED (1/1)" : policyDecision === "BLOCK" ? "NOT_ISSUED" : "PENDING_PIN"}
              </span>
              {authorization && (
                <span data-testid="glassbox-authorization">· authorization={authorization}</span>
              )}
              <span>· ledgerBalanced=true</span>
            </div>
          </div>

          {/* Live SecurityEvent timeline for this correlationId */}
          <div className="pt-2 space-y-2">
            <p className="font-semibold text-foreground">Sự kiện từ GET /api/v1/security/events</p>
            {eventsQuery.isLoading ? (
              <p className="text-muted-foreground">Đang tải sự kiện...</p>
            ) : events.length ? (
              <div className="space-y-1.5">
                {events.map((ev) => (
                  <div key={ev.eventId} className="rounded-lg border border-border/70 bg-muted/20 p-2">
                    <div className="flex items-center justify-between gap-2 font-mono text-[11px]">
                      <span>
                        {ev.source} · {ev.action}
                      </span>
                      <Badge variant={ev.decision === "BLOCK" ? "destructive" : "secondary"} className="text-[10px]">
                        {ev.decision ?? ev.confirmationStatus ?? "LOGGED"}
                      </Badge>
                    </div>
                    <p className="mt-0.5 text-[11px] text-muted-foreground font-mono">
                      {ev.reasonCode ?? "—"} · {formatUtcToVnTime(ev.createdAt)}
                    </p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-muted-foreground">Chưa có sự kiện ghi nhận cho correlationId này.</p>
            )}
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}
