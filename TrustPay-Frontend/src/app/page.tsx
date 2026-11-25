"use client";

import { ArrowRight, LockKeyhole, Mic, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { DemoNotice } from "@/components/shared/demo-notice";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { trustPayClient } from "@/lib/api/client";
import { TrustPayApiError } from "@/lib/api/errors";

export default function WelcomePage() {
  const router = useRouter();
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function handleStartDemo() {
    setLoading(true);
    setErrorMsg(null);
    try {
      await trustPayClient.startSession();
      router.push("/dashboard");
    } catch (err) {
      if (err instanceof TrustPayApiError && err.code === "SESSION_ALREADY_ACTIVE") {
        router.push("/dashboard");
        return;
      }
      setErrorMsg(err instanceof Error ? err.message : "Không thể khởi tạo phiên demo.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen flex flex-col items-center justify-center bg-background p-4 md:p-8">
      <div className="w-full max-w-3xl space-y-6">
        <DemoNotice />

        <Card className="border-border shadow-sm">
          <CardHeader className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <Badge className="bg-primary text-primary-foreground">MoMo Tech Contest 2026</Badge>
              <Badge variant="outline">AI Assistant + Cybersecurity</Badge>
              {trustPayClient.isMockMode && <Badge variant="secondary">Mock Contract Mode</Badge>}
            </div>
            <CardTitle className="text-2xl md:text-3xl font-bold text-primary">
              TrustPay AI &amp; AgentShield
            </CardTitle>
            <CardDescription className="text-base text-foreground/80">
              Trợ lý giao dịch tài chính tiếng Việt (Chat + Voice Push-to-Talk) tách biệt hoàn toàn
              đề xuất AI khỏi quyền ghi sổ thông qua Trusted Draft Card, Demo PIN và AgentShield.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-6">
            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-lg border border-border p-3">
                <Mic className="size-4 text-accent mb-2" />
                <p className="text-sm font-semibold">Voice có kiểm soát</p>
                <p className="text-xs text-muted-foreground mt-1">
                  Chủ động thu âm, bắt buộc bước sửa transcript trước khi gửi.
                </p>
              </div>
              <div className="rounded-lg border border-border p-3">
                <LockKeyhole className="size-4 text-primary mb-2" />
                <p className="text-sm font-semibold">Xác nhận độc lập</p>
                <p className="text-xs text-muted-foreground mt-1">
                  Snapshot bất biến gắn version, Demo PIN và Idempotency-Key.
                </p>
              </div>
              <div className="rounded-lg border border-border p-3">
                <ShieldCheck className="size-4 text-accent mb-2" />
                <p className="text-sm font-semibold">Chứng minh ON vs OFF</p>
                <p className="text-xs text-muted-foreground mt-1">
                  Báo cáo Security Arena cục bộ tách riêng dữ liệu đã làm sạch.
                </p>
              </div>
            </div>

            {errorMsg && (
              <div
                role="alert"
                className="rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive"
              >
                {errorMsg}
              </div>
            )}

            <div className="flex flex-wrap items-center gap-3">
              <Button
                size="lg"
                data-testid="start-demo-btn"
                onClick={handleStartDemo}
                disabled={loading}
                className="min-h-11 gap-2 bg-primary text-primary-foreground hover:bg-primary/90"
              >
                <span>{loading ? "Đang tạo phiên..." : "Bắt đầu phiên demo (10.000.000 đ)"}</span>
                <ArrowRight className="size-4" />
              </Button>
              <Link
                href="/arena"
                className="inline-flex min-h-11 items-center rounded-lg border border-border px-4 text-sm font-medium hover:bg-muted"
              >
                Xem Security Arena (Chỉ đọc)
              </Link>
              <Link
                href="/evaluation"
                className="inline-flex min-h-11 items-center rounded-lg border border-border px-4 text-sm font-medium hover:bg-muted"
              >
                Xem Đánh giá AI/Voice
              </Link>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
