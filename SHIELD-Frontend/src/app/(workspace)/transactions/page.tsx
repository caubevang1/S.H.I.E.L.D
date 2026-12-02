import { WalletActivity } from "@/features/wallet/wallet-activity";

export default function TransactionsPage() {
  return (
    <div className="max-w-3xl space-y-5">
      <section aria-label="Hoạt động gần đây">
        <WalletActivity limit={100} />
      </section>
    </div>
  );
}
