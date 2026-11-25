"use client";

import { ArrowRight, LockKeyhole, ShieldAlert, Sparkles } from "lucide-react";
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
      router.push("/assistant");
    } catch (err) {
      if (err instanceof TrustPayApiError && err.code === "SESSION_ALREADY_ACTIVE") {
        router.push("/assistant");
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
              <Badge variant="outline">AI Assistant + Cybersecurity + Anti-Fraud</Badge>
              {trustPayClient.isMockMode && <Badge variant="secondary">Mock Contract Mode</Badge>}
            </div>
            <CardTitle className="text-2xl md:text-3xl font-bold text-primary">
              TrustPay AI — Quản gia Chi tiêu có Hiến pháp An toàn
            </CardTitle>
            <CardDescription className="text-base text-foreground/80">
              AI đồng hành lập kế hoạch chi tiêu và cân đối khoản chừa theo thời gian thực — nhưng
              nằm dưới Control Plane tất định (AgentShield, Trusted Draft Card &amp; Demo PIN) để bảo vệ từng đồng trên sổ cái.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-6">
            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-lg border border-border p-3">
                <Sparkles className="size-4 text-accent mb-2" />
                <p className="text-sm font-semibold">Quản gia Chi tiêu AI</p>
                <p className="text-xs text-muted-foreground mt-1">
                  Giữ khoản cần chừa, so sánh hóa đơn kỳ trước và tính cân đối 100% từ DB.
                </p>
              </div>
              <div className="rounded-lg border border-border p-3">
                <LockKeyhole className="size-4 text-primary mb-2" />
                <p className="text-sm font-semibold">AgentShield Glass-Box</p>
                <p className="text-xs text-muted-foreground mt-1">
                  Tách Data Plane khỏi Control Plane, chặn prompt injection &amp; phanh lẹm tiền chừa.
                </p>
              </div>
              <div className="rounded-lg border border-border p-3">
                <ShieldAlert className="size-4 text-accent mb-2" />
                <p className="text-sm font-semibold">Chống lừa đảo &amp; Bất biến</p>
                <p className="text-xs text-muted-foreground mt-1">
                  Cảnh báo thúc ép, trùng tên, rớt mạng 0 double debit và chứng minh ON vs OFF.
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
                className="min-h-12 gap-2 bg-primary text-primary-foreground hover:bg-primary/90"
              >
                <span>{loading ? "Đang tạo phiên..." : "Vào Trợ lý Quản gia (Sandbox)"}</span>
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
