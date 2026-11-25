import { ReceiptText, Sparkles, Wallet } from "lucide-react";
import { Brand } from "@/components/layout/brand";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-dvh bg-canvas">
      <main className="mx-auto grid min-h-dvh w-full max-w-6xl content-start lg:grid-cols-[0.95fr_1.05fr] lg:content-center lg:gap-14 lg:px-8 lg:py-10">
        <div className="px-4 pt-[max(1.75rem,env(safe-area-inset-top))] pb-5 sm:px-7 lg:hidden">
          <Brand />
        </div>

        <div className="hero-card-surface hidden min-h-[37rem] flex-col justify-between gap-8 rounded-[32px] p-10 shadow-sm lg:flex">
          <Brand inverted />
          <div className="max-w-sm space-y-7">
            <p className="text-4xl leading-tight font-semibold tracking-tight text-white">
              Ví và trợ lý tài chính tiếng Việt
            </p>
            <ul className="divide-y divide-white/12 text-sm text-white/90">
              <li className="flex items-center gap-3.5 py-4">
                <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-white/12 text-white">
                  <Wallet className="size-4" aria-hidden="true" />
                </span>
                Xem số dư và giao dịch
              </li>
              <li className="flex items-center gap-3.5 py-4">
                <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-white/12 text-white">
                  <Sparkles className="size-4" aria-hidden="true" />
                </span>
                Yêu cầu bằng chữ hoặc giọng nói
              </li>
              <li className="flex items-center gap-3.5 py-4">
                <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-white/12 text-white">
                  <ReceiptText className="size-4" aria-hidden="true" />
                </span>
                Xem lại giao dịch trước khi xác nhận
              </li>
            </ul>
          </div>
          <p className="text-sm text-hero-muted">Ví mô phỏng · AgentShield</p>
        </div>

        <div className="mx-4 rounded-[28px] bg-card px-5 py-7 ring-1 ring-border sm:mx-7 sm:px-8 lg:m-0 lg:grid lg:place-items-center lg:rounded-[32px] lg:px-10">
          {children}
        </div>
        <p className="mx-4 mt-5 pb-6 text-center text-xs text-muted-foreground lg:hidden">Ví mô phỏng</p>
      </main>
    </div>
  );
}
