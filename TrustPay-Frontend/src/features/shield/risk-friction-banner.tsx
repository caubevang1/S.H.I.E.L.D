"use client";

import { AlertTriangle, Volume2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { RiskSignalDto } from "@/lib/api/types";
import { cn } from "@/lib/utils";

interface RiskFrictionBannerProps {
  signals: RiskSignalDto[];
  onPlayTts?: () => void;
  seniorMode?: boolean;
}

export function RiskFrictionBanner({
  signals,
  onPlayTts,
  seniorMode = false,
}: RiskFrictionBannerProps) {
  if (!signals.length) {
    return null;
  }

  return (
    <div
      data-testid="risk-friction-banner"
      role="alert"
      className={cn(
        "rounded-xl border border-amber-500/70 bg-amber-50 p-3 space-y-2 text-xs text-amber-950 dark:bg-amber-950/30 dark:text-amber-100",
        seniorMode && "border-2 text-sm p-3.5"
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold">
          <AlertTriangle className="size-4 shrink-0 text-amber-700 dark:text-amber-300" />
          <span>Cảnh báo an toàn Anti-Fraud</span>
        </div>
        {onPlayTts && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onPlayTts}
            className={cn("h-7 gap-1 text-[11px]", seniorMode && "min-h-12 text-sm")}
          >
            <Volume2 className="size-3" />
            <span>Đọc cảnh báo</span>
          </Button>
        )}
      </div>
      <div className="space-y-1.5">
        {signals.map((sig) => (
          <div key={sig.code} className="rounded-md bg-background/70 p-2 border border-amber-500/30">
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="font-semibold text-foreground">{sig.title}</span>
              <Badge
                variant={sig.severity === "HIGH" ? "destructive" : "outline"}
                className="font-mono text-[10px]"
              >
                {sig.code}
              </Badge>
            </div>
            <p className="mt-1 text-muted-foreground">{sig.message}</p>
          </div>
        ))}
      </div>
    </div>
  );
}
