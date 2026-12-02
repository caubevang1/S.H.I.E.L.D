"use client";

import { ChevronRight, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { ThemeToggle } from "@/components/theme-toggle";
import { ChangeCredential } from "@/features/account/change-credential";
import { ContactSettings } from "@/features/account/contact-settings";
import { setPreference, usePreference } from "@/features/account/preferences";
import { useCurrentUser } from "@/features/account/session";
import { SignOut } from "@/features/account/sign-out";

function getInitials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "TP";
  if (parts.length === 1) return parts[0].slice(0, 2).toLocaleUpperCase("vi-VN");
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toLocaleUpperCase("vi-VN");
}

export default function SettingsPage() {
  const largeText = usePreference("largeText");
  const autoRead = usePreference("autoRead");
  const { data: user } = useCurrentUser();
  return (
    <div className="max-w-3xl space-y-6">
      <h1 className="text-2xl font-bold tracking-tight sm:text-[28px]">Cài đặt</h1>

      <section className="space-y-3" aria-labelledby="settings-account">
        <h2 id="settings-account" className="text-[18px] font-semibold">Tài khoản và bảo mật</h2>
        <div className="divide-y divide-border/80 rounded-[24px] bg-card px-4 ring-1 ring-border/90 sm:px-5">
          <div className="flex min-w-0 items-center gap-3 py-4">
            <span className="grid size-11 shrink-0 place-items-center rounded-full bg-primary text-sm font-bold text-primary-foreground">
              {getInitials(user?.displayName ?? "S.H.I.E.L.D")}
            </span>
            <div className="min-w-0">
              <p className="break-words text-sm font-semibold">{user?.displayName}</p>
              {user?.email && <p className="break-all text-xs text-muted-foreground">{user.email}</p>}
            </div>
          </div>
          {user?.isRegistered && <ChangeCredential kind="password" />}
          {user?.isRegistered && <ChangeCredential kind="pin" />}
          <Link href="/settings/security" className="flex min-h-12 items-center gap-2.5 rounded-xl px-1 text-sm font-medium hover:text-accent">
            <ShieldCheck aria-hidden="true" className="size-4 text-foreground" />
            Nhật ký an toàn
            <ChevronRight className="ml-auto size-4 text-muted-foreground" aria-hidden="true" />
          </Link>
          <SignOut />
        </div>
      </section>

      <ContactSettings />

      <section className="space-y-3" aria-labelledby="settings-display">
        <h2 id="settings-display" className="text-[18px] font-semibold">Giọng nói và hiển thị</h2>
        <div className="divide-y divide-border/80 rounded-[24px] bg-card px-4 ring-1 ring-border/90 sm:px-5">
          <label className="flex min-h-14 items-center justify-between gap-4 py-3 text-sm">
            <span><span className="block font-medium">Chế độ dễ đọc</span><span className="text-xs text-muted-foreground">Chữ lớn hơn trong Trợ lý AI.</span></span>
            <input type="checkbox" data-testid="senior-mode-toggle" checked={largeText} onChange={(e) => setPreference("largeText", e.target.checked)} className="size-5 shrink-0 accent-accent" />
          </label>
          <label className="flex min-h-14 items-center justify-between gap-4 py-3 text-sm">
            <span><span className="block font-medium">Tự động đọc phản hồi</span><span className="text-xs text-muted-foreground">Nghe câu trả lời bằng giọng tổng hợp.</span></span>
            <input type="checkbox" data-testid="tts-autoread-toggle" checked={autoRead} onChange={(e) => setPreference("autoRead", e.target.checked)} className="size-5 shrink-0 accent-accent" />
          </label>
          <div className="flex min-h-14 items-center justify-between gap-4 text-sm">
            <span className="font-medium">Chế độ màu</span>
            <ThemeToggle />
          </div>
        </div>
      </section>
    </div>
  );
}
