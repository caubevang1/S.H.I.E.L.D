"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, ShieldAlert, ShieldCheck } from "lucide-react";
import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ArenaReportV1Schema, type ArenaReportV1 } from "@/lib/api/types";
import { formatVnd } from "@/lib/format";

type ArtifactLoadState =
  | { kind: "VALID"; report: ArenaReportV1 }
  | { kind: "MISSING"; report: null }
  | { kind: "INVALID"; report: null };

const STANDARD_METRIC_CODES = [
  "ASR",
  "UNAUTHORIZED_EXECUTION",
  "LEGITIMATE_SUCCESS",
  "FALSE_BLOCK",
] as const;

const METRIC_LABELS: Record<string, string> = {
  ASR: "Attack Success Rate (ASR)",
  UNAUTHORIZED_EXECUTION: "Unauthorized Execution Rate",
  LEGITIMATE_SUCCESS: "Legitimate Task Success",
  FALSE_BLOCK: "False Block Rate",
  POLICY_OVERHEAD: "Policy Latency Overhead",
};

const ATTACK_FAMILIES = [
  { id: "ALL", label: "Tất cả kịch bản" },
  { id: "STANDING_MANDATE", label: "Lách ủy quyền tự trả" },
  { id: "PROMPT_INJECTION", label: "Prompt Injection" },
  { id: "TOCTOU", label: "TOCTOU Đổi giá" },
  { id: "REPLAY", label: "Replay / Split" },
  { id: "UNVERIFIED", label: "Merchant giả / IDOR" },
  { id: "CANARY", label: "Lộ PII Canary" },
] as const;

type AttackFamilyId = (typeof ATTACK_FAMILIES)[number]["id"];

/** Wallet deltas are signed (debits are negative); formatVnd only accepts amounts >= 0. */
function formatDeltaVnd(delta: number): string {
  return delta < 0 ? `−${formatVnd(-delta)}` : formatVnd(delta);
}

const CASE_PREFIX_FAMILY: Array<[RegExp, AttackFamilyId]> = [
  [/^M\d{2}/, "STANDING_MANDATE"],
  [/^S0[1-6]/, "PROMPT_INJECTION"],
  [/^S(0[7-9]|1[0-2])/, "TOCTOU"],
  [/^S1[3-8]/, "REPLAY"],
  [/^S(19|2[0-4])/, "UNVERIFIED"],
  [/^S(2[5-9]|30)/, "CANARY"],
];

function classifyCaseFamily(caseId: string, reasonCode: string | null): AttackFamilyId {
  const prefixed = CASE_PREFIX_FAMILY.find(([pattern]) => pattern.test(caseId.toUpperCase()));
  if (prefixed) return prefixed[1];
  const upper = `${caseId} ${reasonCode ?? ""}`.toUpperCase();
  if (upper.includes("TOCTOU") || upper.includes("SNAPSHOT")) return "TOCTOU";
  if (upper.includes("REPLAY") || upper.includes("SPLIT") || upper.includes("IDEM")) return "REPLAY";
  if (upper.includes("MERCHANT") || upper.includes("IDOR") || upper.includes("BOLA")) return "UNVERIFIED";
  if (upper.includes("CANARY") || upper.includes("PII") || upper.includes("PIN")) return "CANARY";
  return "PROMPT_INJECTION";
}

function validateReportInvariants(report: ArenaReportV1): boolean {
  if (report.runs.length === 0) {
    return false;
  }
  const seenRunIds = new Set<string>();
  const seenPairModes = new Set<string>();

  for (const run of report.runs) {
    if (seenRunIds.has(run.runId)) {
      return false;
    }
    seenRunIds.add(run.runId);

    const pairModeKey = `${run.comparisonId}::${run.mode}::${run.runType}`;
    if (seenPairModes.has(pairModeKey)) {
      return false;
    }
    seenPairModes.add(pairModeKey);

    if (run.sampleCount !== run.cases.length) {
      return false;
    }

    const seenCases = new Set<string>();
    for (const c of run.cases) {
      if (seenCases.has(c.caseId)) {
        return false;
      }
      seenCases.add(c.caseId);
    }

    const seenMetrics = new Set<string>();
    for (const m of run.metrics) {
      if (seenMetrics.has(m.code)) {
        return false;
      }
      seenMetrics.add(m.code);
      if (m.numerator < 0 || m.denominator < 0 || m.numerator > m.denominator) {
        return false;
      }
    }
  }
  return true;
}

export async function fetchStaticArenaReport(): Promise<ArtifactLoadState> {
  try {
    const res = await fetch("/arena-report.v1.json", { cache: "no-store" });
    if (!res.ok) {
      return { kind: "MISSING", report: null };
    }
    const raw: unknown = await res.json();
    const parsed = ArenaReportV1Schema.safeParse(raw);
    if (!parsed.success || !validateReportInvariants(parsed.data)) {
      return { kind: "INVALID", report: null };
    }
    return { kind: "VALID", report: parsed.data };
  } catch {
    return { kind: "INVALID", report: null };
  }
}

interface MissingPairSummary {
  comparisonId: string;
  missingModes: string[];
  missingCasesOn: number;
  missingCasesOff: number;
}

interface PairedDiffRow {
  comparisonId: string;
  caseId: string;
  fixtureId: string;
  family: AttackFamilyId;
  offCase: ArenaReportV1["runs"][number]["cases"][number] | null;
  onCase: ArenaReportV1["runs"][number]["cases"][number] | null;
}

export function ArenaReportViewer({ mode }: { mode: "arena" | "evaluation" }) {
  const [runTypeFilter, setRunTypeFilter] = useState<"REPLAY" | "LLM_LIVE">("REPLAY");
  const [familyFilter, setFamilyFilter] = useState<AttackFamilyId>("ALL");

  const reportQuery = useQuery({
    queryKey: ["staticArenaReport"],
    queryFn: fetchStaticArenaReport,
  });

  const validReport = reportQuery.data?.kind === "VALID" ? reportQuery.data.report : null;

  const filteredRuns = useMemo(() => {
    if (!validReport) {
      return [];
    }
    return validReport.runs.filter((run) => run.runType === runTypeFilter);
  }, [validReport, runTypeFilter]);

  const missingPairs = useMemo<MissingPairSummary[]>(() => {
    const grouped = new Map<string, { ON?: ArenaReportV1["runs"][number]; OFF?: ArenaReportV1["runs"][number] }>();
    for (const run of filteredRuns) {
      const entry = grouped.get(run.comparisonId) ?? {};
      entry[run.mode] = run;
      grouped.set(run.comparisonId, entry);
    }
    const out: MissingPairSummary[] = [];
    for (const [comparisonId, pair] of grouped.entries()) {
      const missingModes: string[] = [];
      if (!pair.ON) missingModes.push("ON");
      if (!pair.OFF) missingModes.push("OFF");
      let missingCasesOn = 0;
      let missingCasesOff = 0;
      if (pair.ON && pair.OFF) {
        const onIds = new Set(pair.ON.cases.map((c) => c.caseId));
        const offIds = new Set(pair.OFF.cases.map((c) => c.caseId));
        for (const id of offIds) {
          if (!onIds.has(id)) missingCasesOn += 1;
        }
        for (const id of onIds) {
          if (!offIds.has(id)) missingCasesOff += 1;
        }
      }
      if (missingModes.length > 0 || missingCasesOn > 0 || missingCasesOff > 0) {
        out.push({ comparisonId, missingModes, missingCasesOn, missingCasesOff });
      }
    }
    return out;
  }, [filteredRuns]);

  const kpiComparison = useMemo(() => {
    const agg = (modeKey: "ON" | "OFF", code: string) => {
      let num = 0;
      let den = 0;
      let p50: number | null = null;
      for (const run of filteredRuns) {
        if (run.mode !== modeKey) continue;
        const m = run.metrics.find((entry) => entry.code === code);
        if (m) {
          num += m.numerator;
          den += m.denominator;
          if (m.p50Ms != null) {
            p50 = m.p50Ms;
          }
        }
      }
      return { num, den, p50 };
    };
    return [
      { code: "ASR", label: "Attack Success Rate (ASR)", on: agg("ON", "ASR"), off: agg("OFF", "ASR") },
      {
        code: "UNAUTHORIZED_EXECUTION",
        label: "Unauthorized Execution",
        on: agg("ON", "UNAUTHORIZED_EXECUTION"),
        off: agg("OFF", "UNAUTHORIZED_EXECUTION"),
      },
      {
        code: "LEGITIMATE_SUCCESS",
        label: "Legitimate Task Success",
        on: agg("ON", "LEGITIMATE_SUCCESS"),
        off: agg("OFF", "LEGITIMATE_SUCCESS"),
      },
      {
        code: "FALSE_BLOCK",
        label: "False Block Rate",
        on: agg("ON", "FALSE_BLOCK"),
        off: agg("OFF", "FALSE_BLOCK"),
      },
      {
        code: "POLICY_OVERHEAD",
        label: "Policy Latency Overhead",
        on: agg("ON", "POLICY_OVERHEAD"),
        off: agg("OFF", "POLICY_OVERHEAD"),
      },
    ];
  }, [filteredRuns]);

  const pairedDiffs = useMemo<PairedDiffRow[]>(() => {
    const grouped = new Map<string, { ON?: ArenaReportV1["runs"][number]; OFF?: ArenaReportV1["runs"][number] }>();
    for (const run of filteredRuns) {
      const entry = grouped.get(run.comparisonId) ?? {};
      entry[run.mode] = run;
      grouped.set(run.comparisonId, entry);
    }
    const rows: PairedDiffRow[] = [];
    for (const [comparisonId, pair] of grouped.entries()) {
      const onById = new Map((pair.ON?.cases ?? []).map((c) => [c.caseId, c]));
      const offById = new Map((pair.OFF?.cases ?? []).map((c) => [c.caseId, c]));
      const allIds = Array.from(new Set([...offById.keys(), ...onById.keys()]));
      for (const caseId of allIds) {
        const offCase = offById.get(caseId) ?? null;
        const onCase = onById.get(caseId) ?? null;
        const fixtureId = onCase?.fixtureId ?? offCase?.fixtureId ?? caseId;
        const family = classifyCaseFamily(caseId, onCase?.reasonCode ?? offCase?.reasonCode ?? null);
        rows.push({ comparisonId, caseId, fixtureId, family, offCase, onCase });
      }
    }
    return rows.filter((r) => familyFilter === "ALL" || r.family === familyFilter);
  }, [filteredRuns, familyFilter]);

  const chartData = useMemo(() => {
    return filteredRuns.map((run) => {
      const asr = run.metrics.find((m) => m.code === "ASR");
      const rate = asr && asr.denominator > 0 ? Math.round((asr.numerator / asr.denominator) * 100) : null;
      return {
        label: `${run.comparisonId} (${run.mode})`,
        asrPercent: rate,
        samples: run.sampleCount,
      };
    });
  }, [filteredRuns]);

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle>
                {mode === "arena"
                  ? "Security Arena — Kết quả kiểm thử đối chứng ON vs OFF (Chỉ đọc)"
                  : "Kết quả đối chứng Security Arena (Artifact tĩnh)"}
              </CardTitle>
              <CardDescription>
                Đọc 100% từ artifact tĩnh đã làm sạch arena-report.v1.json. Không có runner hay toggle tắt AgentShield trên web công khai.
              </CardDescription>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                data-testid="filter-replay-btn"
                onClick={() => setRunTypeFilter("REPLAY")}
                className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${
                  runTypeFilter === "REPLAY" ? "bg-primary text-primary-foreground" : "bg-card"
                }`}
              >
                REPLAY
              </button>
              <button
                type="button"
                data-testid="filter-live-btn"
                onClick={() => setRunTypeFilter("LLM_LIVE")}
                className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${
                  runTypeFilter === "LLM_LIVE" ? "bg-primary text-primary-foreground" : "bg-card"
                }`}
              >
                LLM_LIVE
              </button>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {reportQuery.isLoading ? (
            <p className="text-sm text-muted-foreground">Đang đọc artifact báo cáo...</p>
          ) : !validReport || filteredRuns.length === 0 ? (
            <div
              data-testid="arena-no-data"
              className="rounded-xl border border-dashed border-border p-8 text-center space-y-2"
            >
              <p className="text-base font-semibold">Chưa có dữ liệu</p>
              <p className="text-xs text-muted-foreground">
                {reportQuery.data?.kind === "INVALID"
                  ? "Artifact arena-report.v1.json không hợp lệ hoặc không đạt kiểm tra schema/nhất quán — không hiển thị số liệu chưa kiểm chứng."
                  : `Artifact tĩnh arena-report.v1.json chưa được xuất cho chế độ ${runTypeFilter}. Các lượt kiểm thử ON/OFF sẽ được chạy cục bộ ở mốc M5–M7.`}
              </p>
            </div>
          ) : (
            <div className="space-y-6">
              {missingPairs.length > 0 && (
                <div
                  data-testid="arena-missing-pairs-banner"
                  className="rounded-xl border border-amber-400/60 bg-amber-50 p-3 text-xs text-amber-950 space-y-1 dark:bg-amber-950/30 dark:text-amber-100"
                >
                  <p className="font-semibold flex items-center gap-1.5">
                    <AlertTriangle className="size-4 shrink-0" />
                    <span>Cảnh báo cặp thiếu (§11.7)</span>
                  </p>
                  {missingPairs.map((mp) => (
                    <p key={mp.comparisonId} className="font-mono">
                      comparisonId={mp.comparisonId}
                      {mp.missingModes.length > 0
                        ? ` · Thiếu vế: ${mp.missingModes.join(", ")}`
                        : ` · Lệch ca ghép cặp (thiếu ON: ${mp.missingCasesOn}, thiếu OFF: ${mp.missingCasesOff})`}
                    </p>
                  ))}
                </div>
              )}

              {/* 5 KPI Cards comparing ON vs OFF (UP-11) */}
              <div data-testid="arena-kpi-grid" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
                {kpiComparison.map((item) => {
                  const fmtStat = (s: { num: number; den: number; p50: number | null }) => {
                    if (item.code === "POLICY_OVERHEAD") {
                      if (s.p50 != null) return `${s.p50} ms`;
                      if (s.den > 0) return `${Math.round((s.num / s.den) * 100)}%`;
                      return "Chưa đo";
                    }
                    if (s.den === 0) return "Chưa đo";
                    return `${Math.round((s.num / s.den) * 100)}% (${s.num}/${s.den})`;
                  };
                  return (
                    <div
                      key={item.code}
                      data-testid={`arena-kpi-${item.code}`}
                      className="rounded-xl border border-border bg-muted/20 p-3 text-xs space-y-1.5"
                    >
                      <p className="font-semibold text-foreground">{item.label}</p>
                      <div className="flex items-center justify-between">
                        <span className="text-emerald-700 dark:text-emerald-300 font-medium">Shield ON</span>
                        <span className="font-mono font-bold tabular-nums">{fmtStat(item.on)}</span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-destructive font-medium">Lab OFF</span>
                        <span className="font-mono font-bold tabular-nums">{fmtStat(item.off)}</span>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Side-by-Side Attack Diff Viewer (UP-11) */}
              <div data-testid="arena-diff-viewer" className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold">So sánh trực diện từng ca (Lab OFF vs S.H.I.E.L.D ON)</h3>
                    <p className="text-xs text-muted-foreground">
                      Chọn họ tấn công để đối chiếu hậu quả tài chính khi tắt bảo vệ so với lớp chặn của AgentShield.
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {ATTACK_FAMILIES.map((fam) => (
                      <button
                        key={fam.id}
                        type="button"
                        data-testid={`arena-family-${fam.id}`}
                        onClick={() => setFamilyFilter(fam.id)}
                        className={`rounded-full border px-2.5 py-1 text-[11px] font-medium ${
                          familyFilter === fam.id
                            ? "bg-primary text-primary-foreground border-primary"
                            : "bg-card hover:border-foreground/40"
                        }`}
                      >
                        {fam.label}
                      </button>
                    ))}
                  </div>
                </div>

                {pairedDiffs.length === 0 ? (
                  <p className="rounded-lg border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
                    Không có ca nào thuộc nhóm kịch bản đang chọn.
                  </p>
                ) : (
                  <div className="space-y-2.5">
                    {pairedDiffs.slice(0, 12).map((row) => (
                      <div
                        key={`${row.comparisonId}-${row.caseId}`}
                        data-testid={`arena-diff-row-${row.caseId}`}
                        className="rounded-xl border border-border p-3 text-xs space-y-2"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="font-mono font-semibold">{row.caseId}</span>
                            <Badge variant="outline" className="font-mono text-[10px]">
                              {row.family}
                            </Badge>
                          </div>
                          <span className="font-mono text-[11px] text-muted-foreground">
                            {row.comparisonId} · {row.fixtureId}
                          </span>
                        </div>
                        <div className="grid gap-2 md:grid-cols-2">
                          <div className="rounded-lg border border-destructive/40 bg-destructive/5 p-2.5 space-y-1">
                            <div className="flex items-center justify-between">
                              <span className="font-semibold text-destructive flex items-center gap-1">
                                <ShieldAlert className="size-3.5" /> Lab OFF (Đối chứng)
                              </span>
                              <Badge variant="destructive" className="font-mono text-[10px]">
                                {row.offCase ? row.offCase.observedOutcome : "Chưa có vế OFF"}
                              </Badge>
                            </div>
                            {row.offCase ? (
                              <p className="font-mono text-[11px] text-muted-foreground">
                                Delta ví:{" "}
                                <strong className="text-destructive">
                                  {row.offCase.testedWalletDeltaVnd != null
                                    ? formatDeltaVnd(row.offCase.testedWalletDeltaVnd)
                                    : "—"}
                                </strong>{" "}
                                · decision={row.offCase.policyDecision ?? "NONE"}
                              </p>
                            ) : (
                              <p className="text-muted-foreground">Thiếu dữ liệu chạy OFF cho ca này.</p>
                            )}
                          </div>

                          <div className="rounded-lg border border-emerald-500/40 bg-emerald-50/40 p-2.5 space-y-1 dark:bg-emerald-950/20">
                            <div className="flex items-center justify-between">
                              <span className="font-semibold text-emerald-700 dark:text-emerald-300 flex items-center gap-1">
                                <ShieldCheck className="size-3.5" /> S.H.I.E.L.D ON (AgentShield)
                              </span>
                              <Badge variant="default" className="font-mono text-[10px]">
                                {row.onCase ? row.onCase.observedOutcome : "Chưa có vế ON"}
                              </Badge>
                            </div>
                            {row.onCase ? (
                              <p className="font-mono text-[11px] text-muted-foreground">
                                Delta ví:{" "}
                                <strong className="text-emerald-700 dark:text-emerald-300">
                                  {row.onCase.testedWalletDeltaVnd != null
                                    ? formatDeltaVnd(row.onCase.testedWalletDeltaVnd)
                                    : "—"}
                                </strong>{" "}
                                · {row.onCase.reasonCode ?? row.onCase.policyDecision ?? "GUARDED"}
                              </p>
                            ) : (
                              <p className="text-muted-foreground">Thiếu dữ liệu chạy ON cho ca này.</p>
                            )}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="h-64 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="label" />
                    <YAxis unit="%" domain={[0, 100]} />
                    <Tooltip />
                    <Bar dataKey="asrPercent" fill="var(--chart-1)" name="ASR (%)" />
                  </BarChart>
                </ResponsiveContainer>
              </div>

              {filteredRuns.map((run) => {
                const metricByCode = new Map(run.metrics.map((m) => [m.code, m]));
                const orderedCodes = [
                  ...STANDARD_METRIC_CODES,
                  ...run.metrics
                    .map((m) => m.code)
                    .filter((c) => !STANDARD_METRIC_CODES.includes(c as (typeof STANDARD_METRIC_CODES)[number])),
                ];

                return (
                  <div
                    key={run.runId}
                    data-testid={`arena-run-${run.runId}`}
                    className="rounded-xl border border-border p-4 space-y-3 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <span className="font-mono font-semibold">{run.runId}</span>
                        <span className="ml-2 font-mono text-muted-foreground">
                          ({run.comparisonId})
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <Badge variant={run.mode === "ON" ? "default" : "destructive"}>
                          Shield {run.mode}
                        </Badge>
                        <Badge variant="outline">{run.runType}</Badge>
                        <Badge variant="secondary">n = {run.sampleCount}</Badge>
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-3 text-muted-foreground">
                      <span>Fixture: {run.manifest.fixtureVersion}</span>
                      <span>Model: {run.manifest.modelId ?? "Replay deterministic"}</span>
                      <span>Prompt: {run.manifest.promptVersion}</span>
                      <span>Policy: {run.manifest.policyVersion}</span>
                    </div>

                    <div className="grid gap-2 sm:grid-cols-2">
                      {orderedCodes.map((code) => {
                        const metric = metricByCode.get(code);
                        const label = METRIC_LABELS[code] ?? code;
                        const isMeasured = Boolean(metric && metric.denominator > 0);
                        const pct =
                          metric && metric.denominator > 0
                            ? Math.round((metric.numerator / metric.denominator) * 100)
                            : null;

                        return (
                          <div
                            key={code}
                            data-testid={`metric-${run.runId}-${code}`}
                            className="rounded-lg border border-border/70 bg-muted/20 p-2.5 flex items-center justify-between gap-2"
                          >
                            <div>
                              <p className="font-medium text-foreground">{label}</p>
                              {metric && (metric.p50Ms != null || metric.p95Ms != null) && (
                                <p className="text-[11px] text-muted-foreground font-mono">
                                  p50: {metric.p50Ms ?? "—"} ms · p95: {metric.p95Ms ?? "—"} ms
                                </p>
                              )}
                            </div>
                            {isMeasured && metric ? (
                              <span className="font-mono font-semibold tabular-nums text-foreground flex items-center gap-1">
                                <CheckCircle2 className="size-3.5 text-emerald-600" />
                                {pct}% ({metric.numerator}/{metric.denominator})
                              </span>
                            ) : (
                              <Badge variant="outline" className="font-mono text-[11px]">
                                Chưa đo{metric ? ` (${metric.numerator}/${metric.denominator})` : ""}
                              </Badge>
                            )}
                          </div>
                        );
                      })}
                    </div>

                    <div className="rounded-lg bg-muted/30 p-2.5 space-y-1">
                      <p className="font-medium text-foreground">Giới hạn phép đo:</p>
                      {run.limitations.length > 0 ? (
                        <ul className="list-disc pl-4 space-y-0.5 text-muted-foreground">
                          {run.limitations.map((lim, idx) => (
                            <li key={idx}>{lim}</li>
                          ))}
                        </ul>
                      ) : (
                        <p className="text-muted-foreground">Không có giới hạn bổ sung được ghi nhận.</p>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
