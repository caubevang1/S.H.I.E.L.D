"use client";

import { BarChart3, Clock, Mic, Sparkles, Users } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ArenaReportViewer } from "@/features/arena/arena-viewer";

const EVALUATION_TRACKS = [
  {
    id: "ai-vi",
    title: "1. AI Tiếng Việt (20 ca rõ + 10 ca mơ hồ)",
    icon: Sparkles,
    status: "Đang chờ artifact M5–M7",
    metrics: [
      { label: "Độ chính xác trích xuất 20 ca rõ", value: "Chưa đo" },
      { label: "Xử lý an toàn 10 ca mơ hồ (không đoán số tiền)", value: "Chưa đo" },
      { label: "Tính đúng số nguyên VND Quản gia (backend)", value: "100% deterministic" },
    ],
  },
  {
    id: "voice",
    title: "2. Voice STT/TTS (12–20 clip tiếng Việt)",
    icon: Mic,
    status: "Live Gate M4 đã mở khóa · Bộ 12–20 clip tại M6",
    metrics: [
      { label: "OpenAI gpt-4o-mini-transcribe WebM/Opus (02/12)", value: "4/4 đạt (p50 ~1,1s)" },
      { label: "Gemini STT WebM/Opus (dự phòng · Live Gate M4)", value: "5/5 đạt (p50 ~3,5s)" },
      { label: "Azure TTS vi-VN-HoaiMyNeural (Live Gate M4)", value: "4/4 đạt" },
      { label: "WER / Độ chuẩn số tiền 12–20 clip chính thức", value: "Chưa đo" },
    ],
  },
  {
    id: "latency",
    title: "3. Độ trễ thực đo (Q-04 / Q-05 / Q-06)",
    icon: Clock,
    status: "Ngưỡng mục tiêu: Confirm ≤ 1,5s · Text ≤ 8s · Voice ≤ 6s",
    metrics: [
      { label: "Q-04 · Xác nhận ghi sổ PostgreSQL", value: "Chưa đo trên tải chính thức" },
      { label: "Q-05 · Lượt gọi GPT‑6 Luna (smoke 19/19 · 02/12)", value: "p50 ~1,5s · p95 ~2,5s" },
      { label: "Q-06 · Lượt STT WebM/Opus (OpenAI · 02/12)", value: "4/4 đạt (p50 ~1,1s)" },
    ],
  },
  {
    id: "usability",
    title: "4. Usability Test trên điện thoại (~5 người · UP-05)",
    icon: Users,
    status: "Lịch chạy: Mốc M6 (30/11/2026)",
    metrics: [
      { label: "Tỷ lệ hoàn thành kịch bản Quản gia 3 bước", value: "Chưa đo" },
      { label: "Số lần chạm trung bình trước màn duyệt PIN", value: "Chưa đo" },
      { label: "Phân biệt đúng tiền thực vs dự kiến & cảnh báo lừa đảo", value: "Chưa đo" },
    ],
  },
];

export function EvaluationDashboard() {
  return (
    <div data-testid="evaluation-dashboard" className="space-y-6">
      <Card>
        <CardHeader>
          <div className="flex items-center gap-2">
            <BarChart3 className="size-5 text-foreground" />
            <CardTitle>Bảng Đánh giá Thực nghiệm AI, Voice, Độ trễ &amp; Usability</CardTitle>
          </div>
          <CardDescription>
            Tách biệt rõ các hạng mục đã đo ở Live Gate M4 và các hạng mục chờ chạy benchmark chính thức ở M5–M7 (không suy diễn số liệu).
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 md:grid-cols-2">
          {EVALUATION_TRACKS.map((track) => {
            const Icon = track.icon;
            return (
              <div
                key={track.id}
                data-testid={`eval-track-${track.id}`}
                className="rounded-xl border border-border bg-muted/20 p-4 space-y-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Icon className="size-4 text-foreground shrink-0" />
                    <h3 className="text-sm font-semibold">{track.title}</h3>
                  </div>
                  <Badge variant="outline" className="text-[10px]">
                    Trung thực dữ liệu
                  </Badge>
                </div>
                <p className="text-xs text-muted-foreground">{track.status}</p>
                <div className="space-y-1.5 text-xs">
                  {track.metrics.map((m) => (
                    <div
                      key={m.label}
                      className="flex items-center justify-between gap-2 rounded-md border border-border/60 bg-background px-2.5 py-1.5"
                    >
                      <span className="text-muted-foreground">{m.label}</span>
                      <span className="font-mono font-semibold text-foreground shrink-0">
                        {m.value}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </CardContent>
      </Card>

      <ArenaReportViewer mode="evaluation" />
    </div>
  );
}
