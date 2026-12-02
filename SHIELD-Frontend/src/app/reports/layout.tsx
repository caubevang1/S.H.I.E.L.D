import Link from "next/link";
import { Brand } from "@/components/layout/brand";

export default function ReportsLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-dvh bg-canvas">
      <header className="border-b border-border/80 bg-card pt-[env(safe-area-inset-top)]">
        <div className="mx-auto flex min-h-16 max-w-6xl items-center justify-between gap-3 px-4 md:px-8">
          <Link href="/" aria-label="Về S.H.I.E.L.D" className="rounded-xl"><Brand /></Link>
          <span className="text-xs font-medium text-muted-foreground">Báo cáo kỹ thuật</span>
        </div>
      </header>
      <main className="mx-auto w-full max-w-6xl space-y-6 px-4 py-6 md:px-8">{children}</main>
    </div>
  );
}
