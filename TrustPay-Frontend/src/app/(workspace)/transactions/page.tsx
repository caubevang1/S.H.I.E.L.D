"use client";

import { useQuery } from "@tanstack/react-query";
import { ReceiptText } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { trustPayClient } from "@/lib/api/client";
import { formatOperationLabel, formatUtcToVnTime, formatVnd } from "@/lib/format";

export default function TransactionsPage() {
  const [cursor, setCursor] = useState<string | undefined>(undefined);
  const query = useQuery({
    queryKey: ["transactions", cursor ?? "first"],
    queryFn: () => trustPayClient.listTransactions(cursor),
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Lịch sử giao dịch đã commit</CardTitle>
        <CardDescription>
          Chỉ hiển thị giao dịch đã hoàn tất nguyên tử trên PostgreSQL trong phiên hiện tại.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {query.isLoading ? (
          <p className="text-sm text-muted-foreground">Đang tải...</p>
        ) : query.data?.items.length ? (
          <div className="divide-y divide-border">
            {query.data.items.map((item) => (
              <Link
                key={item.transactionId}
                href={`/transactions/${item.transactionId}`}
                className="flex items-center justify-between py-3 px-2 rounded-lg hover:bg-muted/30"
              >
                <div className="flex items-center gap-3">
                  <ReceiptText className="size-4 text-primary" />
                  <div>
                    <p className="text-sm font-medium">{item.recipientDisplayName}</p>
                    <p className="text-xs text-muted-foreground">
                      {formatOperationLabel(item.operation)} · {formatUtcToVnTime(item.committedAt)}
                    </p>
                  </div>
                </div>
                <div className="text-right">
                  <p className="text-sm font-semibold tabular-nums">-{formatVnd(item.totalVnd)}</p>
                  <Badge variant="outline" className="text-[10px]">
                    {item.status}
                  </Badge>
                </div>
              </Link>
            ))}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">Chưa có giao dịch nào trong phiên.</p>
        )}

        {query.data?.page.hasMore && query.data.page.nextCursor && (
          <Button variant="outline" onClick={() => setCursor(query.data.page.nextCursor!)}>
            Trang tiếp theo
          </Button>
        )}
      </CardContent>
    </Card>
  );
}
