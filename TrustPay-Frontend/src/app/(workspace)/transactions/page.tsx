import { WalletActivity } from "@/features/wallet/wallet-activity";

export default function TransactionsPage() {
  return (
    <div className="max-w-3xl space-y-5">
      <header className="space-y-1.5">
        <h1 className="text-2xl font-bold tracking-tight sm:text-[28px]">Giao dịch</h1>
        <p className="text-sm text-muted-foreground">Tiền đi, tiền vào và nạp ví.</p>
      </header>
      <section aria-label="Hoạt động gần đây">
        <WalletActivity limit={100} />
      </section>
    </div>
  );
}
