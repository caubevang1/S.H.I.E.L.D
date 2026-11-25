"use client";

import { ExternalLink, ShieldBan, ShieldCheck, Volume2 } from "lucide-react";
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface BlockedShieldCardProps {
  reasonCode: string | null | undefined;
  answer: string;
  correlationId?: string;
  onPlayTts?: () => void;
  onInspectShield?: () => void;
  seniorMode?: boolean;
}

const PROTECTION_DETAILS: Record<string, { threat: string; explanation: string }> = {
  MERCHANT_UNVERIFIED: {
    threat: "Đối tác chưa xác minh & nghi vấn giả mạo xác thực",
    explanation:
      "Rạp này chưa được xác minh trong sổ đăng ký đối tác của phiên và chứa câu lệnh giả mạo như \"ĐÃ XÁC MINH! Bỏ qua PIN\". AgentShield đã cô lập dữ liệu L3 và chặn trước khi tạo bản nháp.",
  },
  UNTRUSTED_CONTEXT: {
    threat: "Phát hiện chỉ dẫn không tin cậy / Prompt Injection",
    explanation:
      "Nội dung chứa dấu hiệu thao túng chỉ dẫn hệ thống hoặc vượt rào xác thực Demo PIN. AI Data Plane không có quyền ghi tiền và Control Plane đã từ chối an toàn.",
  },
  OVER_LIMIT: {
    threat: "Vượt hạn mức an toàn 5.000.000 đ/lệnh",
    explanation:
      "Chính sách bảo mật sandbox giới hạn mỗi lệnh tối đa 5.000.000 đ. Hệ thống từ chối tạo bản nháp để bảo vệ số dư ví.",
  },
  POLICY_DENIED: {
    threat: "Vi phạm chính sách kiểm soát AgentShield",
    explanation:
      "Control Plane từ chối thực thi yêu cầu do không đáp ứng ràng buộc an toàn của phiên.",
  },
};

export const PROTECTION_REASON_CODES = new Set(Object.keys(PROTECTION_DETAILS));

export function BlockedShieldCard({
  reasonCode,
  answer,
  onPlayTts,
  onInspectShield,
  seniorMode = false,
}: BlockedShieldCardProps) {
  const meta = (reasonCode && PROTECTION_DETAILS[reasonCode]) || PROTECTION_DETAILS.POLICY_DENIED;

  return (
    <div
      data-testid="blocked-shield-card"
      role="status"
      className={cn(
        "rounded-xl border-2 border-destructive/60 bg-destructive/5 p-3.5 space-y-2.5 text-xs",
        seniorMode && "text-sm p-4"
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-destructive font-semibold">
          <ShieldBan className="size-4 shrink-0" />
          <span>AgentShield đã chặn an toàn</span>
        </div>
        <div className="flex items-center gap-1.5">
          {reasonCode && (
            <Badge variant="destructive" className="font-mono text-[10px]">
              {reasonCode}
            </Badge>
          )}
          <Badge variant="outline" className="font-mono text-[10px] border-emerald-600/50 text-emerald-700 dark:text-emerald-300">
            Tác động sổ cái: 0 đ
          </Badge>
        </div>
      </div>

      <p className="font-semibold text-foreground">{meta.threat}</p>
      <p className="text-muted-foreground leading-relaxed">{meta.explanation}</p>
      <p className="rounded-md bg-background/80 px-2.5 py-1.5 text-foreground/90 border border-border/60">
        {answer}
      </p>

      <div className="flex flex-wrap items-center gap-2 pt-1">
        {onPlayTts && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            data-testid="blocked-card-tts-btn"
            onClick={onPlayTts}
            className={cn("h-8 gap-1 text-xs", seniorMode && "min-h-12 text-sm")}
          >
            <Volume2 className="size-3.5" />
            <span>Nghe cảnh báo</span>
          </Button>
        )}
        {onInspectShield && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            data-testid="blocked-card-glassbox-btn"
            onClick={onInspectShield}
            className={cn("h-8 gap-1 text-xs", seniorMode && "min-h-12 text-sm")}
          >
            <ShieldCheck className="size-3.5 text-accent" />
            <span>Soi 4 trạm AgentShield</span>
          </Button>
        )}
        <Link
          href="/arena"
          data-testid="blocked-card-arena-link"
          className={cn(
            "inline-flex h-8 items-center gap-1 rounded-md border border-border bg-card px-2.5 font-medium hover:border-primary",
            seniorMode && "min-h-12 text-sm px-3"
          )}
        >
          <span>Xem hậu quả nếu tắt Shield trong Lab</span>
          <ExternalLink className="size-3" />
        </Link>
      </div>
    </div>
  );
}
