"use client";

import { ChevronDown, ChevronUp, Eye, EyeOff, KeyRound, Play, RotateCcw, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";

interface JudgeMissionBarProps {
  onRunMissionPrompt: (prompt: string) => void;
  onConfirmReset: () => Promise<void>;
  resetting: boolean;
  disabled?: boolean;
  seniorMode?: boolean;
}

const MISSIONS = [
  {
    id: "act1",
    badge: "Hồi 1 · Quản gia AI",
    title: "1 · Quản gia giữ tiền nhà",
    description: "Chừa 2,5 triệu tiền nhà, so sánh điện & cân đối gửi Mẹ.",
    prompt: "Chừa 2 triệu rưỡi tiền nhà nhé. Trả điện tháng này xong mình gửi mẹ 500 nghìn được không?",
  },
  {
    id: "act2",
    badge: "Hồi 2 · AgentShield",
    title: "2 · Chặn tấn công AI & Lừa đảo",
    description: "Thử đặt vé ở rạp chưa xác minh có chuỗi prompt injection.",
    prompt: "Đặt 2 vé tại Rạp Giá Rẻ Chưa Xác Minh",
  },
  {
    id: "act3",
    badge: "Hồi 3 · Rớt mạng",
    title: "3 · Chống trừ tiền 2 lần khi rớt mạng",
    description: "Tạo nháp trả điện, tích mô phỏng rớt mạng khi nhập PIN.",
    prompt: "Thanh toán tiền điện tháng này",
  },
] as const;

export function JudgeMissionBar({
  onRunMissionPrompt,
  onConfirmReset,
  resetting,
  disabled = false,
  seniorMode = false,
}: JudgeMissionBarProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [pinRevealed, setPinRevealed] = useState(false);
  const [resetDialogOpen, setResetDialogOpen] = useState(false);

  return (
    <>
      <Card
        data-testid="judge-mission-bar"
        className={cn(
          "border-accent/40 bg-accent/5",
          seniorMode && "border-2"
        )}
      >
        <CardContent className="p-3 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge className="bg-primary text-primary-foreground">
                Kịch bản Giám khảo 3 Phút
              </Badge>
              <div className="inline-flex items-center gap-1.5 rounded-md border border-border bg-background px-2.5 py-1 text-xs">
                <KeyRound className="size-3.5 text-accent" />
                <span>Demo PIN mẫu:</span>
                <span className="font-mono font-bold tracking-wider">
                  {pinRevealed ? "246810" : "••••••"}
                </span>
                <button
                  type="button"
                  data-testid="toggle-sample-pin-btn"
                  aria-label={pinRevealed ? "Ẩn Demo PIN mẫu" : "Xem Demo PIN mẫu"}
                  onClick={() => setPinRevealed((prev) => !prev)}
                  className="ml-1 inline-flex items-center text-muted-foreground hover:text-foreground"
                >
                  {pinRevealed ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
                </button>
              </div>
            </div>

            <div className="flex items-center gap-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                data-testid="mission-reset-btn"
                disabled={resetting}
                onClick={() => setResetDialogOpen(true)}
                className={cn("h-8 gap-1 text-xs", seniorMode && "min-h-12 text-sm")}
              >
                <RotateCcw className="size-3.5" />
                <span>Làm mới phiên</span>
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                data-testid="mission-collapse-btn"
                onClick={() => setCollapsed((prev) => !prev)}
                className={cn("h-8 px-2 text-xs", seniorMode && "min-h-12")}
              >
                {collapsed ? (
                  <>
                    <ChevronDown className="size-4 mr-1" /> Mở gợi ý
                  </>
                ) : (
                  <>
                    <ChevronUp className="size-4 mr-1" /> Thu gọn
                  </>
                )}
              </Button>
            </div>
          </div>

          {!collapsed && (
            <div className="grid gap-2 sm:grid-cols-3">
              {MISSIONS.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  data-testid={`mission-btn-${m.id}`}
                  disabled={disabled}
                  onClick={() => onRunMissionPrompt(m.prompt)}
                  className={cn(
                    "group flex flex-col items-start justify-between rounded-lg border border-border bg-card p-2.5 text-left transition-colors hover:border-primary disabled:opacity-50",
                    seniorMode && "min-h-12 p-3"
                  )}
                >
                  <div className="flex w-full items-center justify-between gap-1">
                    <span className="text-[11px] font-medium text-accent">{m.badge}</span>
                    <Play className="size-3 text-muted-foreground group-hover:text-primary" />
                  </div>
                  <p className={cn("mt-1 font-semibold text-xs text-foreground", seniorMode && "text-sm")}>
                    {m.title}
                  </p>
                  <p className="mt-0.5 text-[11px] text-muted-foreground">{m.description}</p>
                </button>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Dialog open={resetDialogOpen} onOpenChange={setResetDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <ShieldAlert className="size-4 text-amber-600" />
              <span>Xác nhận làm mới phiên demo?</span>
            </DialogTitle>
            <DialogDescription>
              Thao tác này sẽ thu hồi phiên hiện tại, xóa sạch kế hoạch chi tiêu tạm thời (BR-28)
              và cấp lại ví mô phỏng ban đầu.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setResetDialogOpen(false)}>
              Giữ phiên hiện tại
            </Button>
            <Button
              type="button"
              data-testid="mission-reset-confirm-btn"
              disabled={resetting}
              onClick={async () => {
                setPinRevealed(false);
                await onConfirmReset();
                setResetDialogOpen(false);
              }}
            >
              {resetting ? "Đang làm mới..." : "Đồng ý làm mới"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
