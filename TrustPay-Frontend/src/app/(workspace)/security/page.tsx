"use client";

import { useQuery } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { trustPayClient } from "@/lib/api/client";
import { mapReasonToVietnamese } from "@/lib/api/errors";
import { formatUtcToVnTime } from "@/lib/format";

export default function SecurityPage() {
  const eventsQuery = useQuery({
    queryKey: ["securityEvents"],
    queryFn: () => trustPayClient.listSecurityEvents(),
  });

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
      <CardContent>
        {eventsQuery.isLoading ? (
          <p className="text-sm text-muted-foreground">Đang tải sự kiện...</p>
        ) : eventsQuery.data?.items.length ? (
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
        ) : (
          <p className="text-sm text-muted-foreground">Chưa có sự kiện bảo mật trong phiên này.</p>
        )}
      </CardContent>
    </Card>
  );
}
