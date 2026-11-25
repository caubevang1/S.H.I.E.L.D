"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronLeft } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Button } from "@/components/ui/button";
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
    <div className="max-w-2xl space-y-4">
      <Link href="/transactions" className="inline-flex min-h-11 items-center gap-1 rounded-lg text-sm font-semibold text-accent hover:underline">
        <ChevronLeft className="size-4" aria-hidden="true" /> Giao dịch
      </Link>
      <h1 className="text-2xl font-bold tracking-tight">Chi tiết giao dịch</h1>
      {txQuery.isLoading ? (
        <p className="text-sm text-muted-foreground">Đang tải biên nhận...</p>
      ) : txQuery.data ? (
        <TransactionReceiptCard receipt={txQuery.data.receipt} />
      ) : (
        <div className="space-y-3 rounded-[22px] bg-card p-4">
          <p role="alert" className="text-sm text-destructive">
            {txQuery.error?.message ?? "Chưa tải được biên nhận giao dịch."}
          </p>
          <Button variant="outline" onClick={() => void txQuery.refetch()}>Thử lại</Button>
        </div>
      )}
    </div>
  );
}
