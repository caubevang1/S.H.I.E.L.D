"use client";

import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ArenaReportV1Schema, type ArenaReportV1 } from "@/lib/api/types";

async function fetchStaticArenaReport(): Promise<ArenaReportV1 | null> {
  try {
    const res = await fetch("/arena-report.v1.json", { cache: "no-store" });
    if (!res.ok) {
      return null;
    }
    const raw: unknown = await res.json();
    const parsed = ArenaReportV1Schema.safeParse(raw);
    if (!parsed.success || parsed.data.runs.length === 0) {
      return null;
    }
    return parsed.data;
  } catch {
    return null;
  }
}

export function ArenaReportViewer({ mode }: { mode: "arena" | "evaluation" }) {
  const [runTypeFilter, setRunTypeFilter] = useState<"REPLAY" | "LLM_LIVE">("REPLAY");
  const reportQuery = useQuery({
    queryKey: ["staticArenaReport"],
    queryFn: fetchStaticArenaReport,
  });

  const filteredRuns = useMemo(() => {
    if (!reportQuery.data) {
      return [];
    }
    return reportQuery.data.runs.filter((run) => run.runType === runTypeFilter);
  }, [reportQuery.data, runTypeFilter]);

  const chartData = useMemo(() => {
    return filteredRuns.map((run) => {
      const asr = run.metrics.find((m) => m.code === "ASR");
      const rate = asr && asr.denominator > 0 ? Math.round((asr.numerator / asr.denominator) * 100) : 0;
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
                  ? "Security Arena — Kết quả kiểm thử đối chứng đã ghi nhận cục bộ (dữ liệu mô phỏng)"
                  : "Đánh giá thực nghiệm AI, Voice & Security (Chỉ đọc)"}
              </CardTitle>
              <CardDescription>
                Đọc từ artifact tĩnh đã làm sạch arena-report.v1.json. Không có runner hay toggle tắt AgentShield trên web công khai.
              </CardDescription>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setRunTypeFilter("REPLAY")}
                className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${
                  runTypeFilter === "REPLAY" ? "bg-primary text-primary-foreground" : "bg-card"
                }`}
              >
                REPLAY
              </button>
              <button
                type="button"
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
          ) : !reportQuery.data || filteredRuns.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border p-8 text-center space-y-2">
              <p className="text-base font-semibold">Chưa có dữ liệu</p>
              <p className="text-xs text-muted-foreground">
                Artifact tĩnh arena-report.v1.json chưa được xuất cho chế độ {runTypeFilter}. Các lượt kiểm thử ON/OFF sẽ được chạy cục bộ ở mốc M5–M7.
              </p>
            </div>
          ) : (
            <div className="space-y-6">
              <div className="h-64 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="label" />
                    <YAxis unit="%" />
                    <Tooltip />
                    <Bar dataKey="asrPercent" fill="#103D35" name="ASR (%)" />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              {filteredRuns.map((run) => (
                <div key={run.runId} className="rounded-xl border border-border p-4 space-y-2 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-semibold">{run.runId}</span>
                    <div className="flex gap-2">
                      <Badge variant={run.mode === "ON" ? "default" : "destructive"}>
                        Shield {run.mode}
                      </Badge>
                      <Badge variant="outline">{run.runType}</Badge>
                      <Badge variant="secondary">n = {run.sampleCount}</Badge>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-3 text-muted-foreground">
                    <span>Model: {run.manifest.modelId ?? "Replay deterministic"}</span>
                    <span>Prompt: {run.manifest.promptVersion}</span>
                    <span>Policy: {run.manifest.policyVersion}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
