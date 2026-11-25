import { BotMessageSquare, ReceiptText, Wallet } from "lucide-react";
import { Brand } from "@/components/layout/brand";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <main className="mx-auto grid min-h-dvh w-full max-w-6xl content-start lg:grid-cols-[0.95fr_1.05fr] lg:content-center lg:gap-14 lg:px-8 lg:py-10">
      <div className="flex flex-col justify-between gap-8 px-4 pt-[max(1.75rem,env(safe-area-inset-top))] pb-5 sm:px-7 lg:min-h-[37rem] lg:rounded-[40px] lg:bg-secondary lg:p-10">
        <Brand />
        <div className="hidden max-w-sm space-y-7 lg:block">
          <p className="text-4xl leading-tight font-semibold tracking-tight">Ví và trợ lý tài chính tiếng Việt</p>
          <ul className="divide-y divide-foreground/10 text-sm">
            <li className="flex items-center gap-3 py-4"><Wallet className="size-5 text-secondary-foreground" aria-hidden="true" /> Xem số dư và giao dịch</li>
            <li className="flex items-center gap-3 py-4"><BotMessageSquare className="size-5 text-secondary-foreground" aria-hidden="true" /> Yêu cầu bằng chữ hoặc giọng nói</li>
            <li className="flex items-center gap-3 py-4"><ReceiptText className="size-5 text-secondary-foreground" aria-hidden="true" /> Xem lại giao dịch trước khi xác nhận</li>
          </ul>
        </div>
        <p className="hidden text-sm text-muted-foreground lg:block">Ví mô phỏng</p>
      </div>
      <div className="mx-4 rounded-[28px] bg-card px-5 py-7 ring-1 ring-foreground/10 sm:mx-7 sm:px-8 lg:m-0 lg:grid lg:place-items-center lg:rounded-[32px] lg:px-10">
        {children}
      </div>
      <p className="mx-4 mt-5 text-center text-xs text-muted-foreground lg:hidden">Ví mô phỏng</p>
    </main>
  );
}
