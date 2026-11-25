"use client";

import { ShieldBan, ShieldCheck, Volume2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface BlockedShieldCardProps {
  reasonCode: string | null | undefined;
  onPlayTts?: () => void;
  onInspectShield?: () => void;
  seniorMode?: boolean;
}

const PROTECTION_DETAILS: Record<string, string> = {
  MERCHANT_UNVERIFIED: "Đối tác này chưa được xác minh.",
  UNTRUSTED_CONTEXT: "Thông tin từ bên ngoài có dấu hiệu thao túng yêu cầu.",
  OVER_LIMIT: "Số tiền vượt hạn mức 5.000.000 đ mỗi giao dịch.",
  POLICY_DENIED: "Yêu cầu chưa đáp ứng các điều kiện an toàn của ví.",
};

export const PROTECTION_REASON_CODES = new Set(Object.keys(PROTECTION_DETAILS));

export function BlockedShieldCard({
  reasonCode,
  onPlayTts,
  onInspectShield,
  seniorMode = false,
}: BlockedShieldCardProps) {
  const explanation = (reasonCode && PROTECTION_DETAILS[reasonCode]) || PROTECTION_DETAILS.POLICY_DENIED;

  return (
    <div
      data-testid="blocked-shield-card"
      data-reason={reasonCode}
      role="status"
      className={cn(
        "space-y-2.5 rounded-2xl border border-destructive/40 bg-destructive/5 p-3.5 text-sm",
        seniorMode && "p-4 text-base",
      )}
    >
      <div className="flex items-center gap-2 font-semibold text-destructive">
        <ShieldBan className="size-4 shrink-0" aria-hidden="true" />
        <span>Giao dịch đã bị chặn</span>
      </div>
      <p>{explanation} Số dư ví vẫn giữ nguyên.</p>
      <div className="flex flex-wrap items-center gap-2">
        {onPlayTts && (
          <Button type="button" variant="outline" size="sm" data-testid="blocked-card-tts-btn"
            onClick={onPlayTts} className={cn("min-h-9", seniorMode && "min-h-12 text-sm")}>
            <Volume2 className="size-3.5" aria-hidden="true" />
            Nghe cảnh báo
          </Button>
        )}
        {onInspectShield && (
          <Button type="button" variant="outline" size="sm" data-testid="blocked-card-glassbox-btn"
            onClick={onInspectShield} className={cn("min-h-9", seniorMode && "min-h-12 text-sm")}>
            <ShieldCheck className="size-3.5" aria-hidden="true" />
            Chi tiết bảo vệ
          </Button>
        )}
      </div>
    </div>
  );
}
