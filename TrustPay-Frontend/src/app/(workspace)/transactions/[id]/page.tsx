"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { TransactionReceiptCard } from "@/features/transactions/transaction-receipt-card";
import { trustPayClient } from "@/lib/api/client";

export default function TransactionDetailPage() {
  const params = useParams<{ id: string }>();
  const txQuery = useQuery({
    queryKey: ["transaction", params.id],
    queryFn: () => trustPayClient.getTransaction(params.id),
    enabled: Boolean(params.id),
  });

  return (
    <div className="space-y-4">
      <Link href="/transactions" className="text-sm text-accent hover:underline">
        ← Quay lại lịch sử giao dịch
      </Link>
      {txQuery.isLoading ? (
        <p className="text-sm text-muted-foreground">Đang tải biên nhận...</p>
      ) : txQuery.data ? (
        <TransactionReceiptCard receipt={txQuery.data.receipt} />
      ) : (
        <p className="text-sm text-destructive">Không tìm thấy biên nhận giao dịch trong phiên này.</p>
      )}
    </div>
  );
}
