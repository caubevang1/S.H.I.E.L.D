import { ShieldCheck } from "lucide-react";

export function DemoNotice({ compact = false }: { compact?: boolean }) {
  return (
    <div
      role="status"
      className="flex items-center gap-2 rounded-lg border border-amber-300/70 bg-amber-50 px-3 py-2 text-xs text-amber-950 dark:border-amber-700/50 dark:bg-amber-950/40 dark:text-amber-100"
    >
      <ShieldCheck className="size-4 shrink-0 text-amber-700 dark:text-amber-300" />
      <span>
        {compact
          ? "Môi trường mô phỏng Sandbox — Không kết nối tiền thật hoặc API MoMo/ngân hàng."
          : "Môi trường thử nghiệm TrustPay Sandbox: Toàn bộ số dư VND, danh bạ, hóa đơn và merchant là dữ liệu mô phỏng. Không kết nối tiền thật, tài khoản thật hoặc API thanh toán của MoMo/ngân hàng."}
      </span>
    </div>
  );
}
