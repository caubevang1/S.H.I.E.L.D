"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { trustPayClient } from "@/lib/api/client";
import { TrustPayApiError } from "@/lib/api/errors";
import { formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

interface TopUpProps {
  variant?: "default" | "hero";
  triggerClassName?: string;
  onNotice?: (message: string | null) => void;
}

export function TopUp({ variant = "default", triggerClassName, onNotice }: TopUpProps) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const submitting = useRef(false);

  function publishNotice(message: string | null) {
    if (onNotice) {
      onNotice(message);
    } else {
      setNotice(message);
    }
  }

  async function refreshWallet() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["wallet"] }),
      queryClient.invalidateQueries({ queryKey: ["walletActivity"] }),
    ]);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current) return;
    const form = event.currentTarget;
    submitting.current = true;
    setPending(true);
    setError(null);
    publishNotice(null);
    try {
      const result = await trustPayClient.topUpWallet(Number(new FormData(form).get("amount")));
      setOpen(false);
      publishNotice(`Đã nạp ${formatVnd(result.amountVnd)} vào ví.`);
      await refreshWallet();
    } catch (err) {
      if (err instanceof TrustPayApiError && (err.isNetworkOrTimeout || err.status >= 500)) {
        setOpen(false);
        publishNotice("Chưa xác minh được kết quả. Hãy kiểm tra giao dịch gần đây trước khi nạp lại.");
        await refreshWallet();
      } else {
        setError(err instanceof Error ? err.message : "Không thể nạp tiền. Vui lòng thử lại.");
      }
    } finally {
      submitting.current = false;
      setPending(false);
    }
  }

  const triggerButton = (
    <Button
      type="button"
      variant="outline"
      aria-label="Nạp tiền mô phỏng"
      className={cn(
        variant === "hero"
          ? "h-12 w-full rounded-2xl border-transparent bg-white font-semibold text-[#111214] shadow-xs hover:bg-white/90 hover:text-[#111214] dark:bg-white dark:text-[#111214] dark:hover:bg-white/90"
          : "border-border",
        triggerClassName,
      )}
    />
  );

  return (
    <div className={cn(!onNotice && "space-y-2")}>
      <Dialog
        open={open}
        onOpenChange={(next) => {
          if (submitting.current) return;
          setError(null);
          setOpen(next);
        }}
      >
        <DialogTrigger render={triggerButton}>
          <Plus aria-hidden="true" className="size-4" /> Nạp tiền
        </DialogTrigger>
        <DialogContent mobileSheet>
          <DialogHeader>
            <DialogTitle>Nạp tiền mô phỏng</DialogTitle>
            <DialogDescription>Thêm từ 10.000 đ đến 50.000.000 đ vào ví mô phỏng.</DialogDescription>
          </DialogHeader>
          <form onSubmit={submit} className="space-y-4">
            <label className="block space-y-2 text-sm font-medium">
              <span>Số tiền (VND)</span>
              <Input name="amount" type="number" inputMode="numeric" min={10000} max={50000000} step={1} required />
            </label>
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            <Button type="submit" className="w-full" disabled={pending}>{pending ? "Đang nạp…" : "Nạp vào ví"}</Button>
          </form>
        </DialogContent>
      </Dialog>
      {!onNotice && notice && <p role="status" className="text-sm text-muted-foreground">{notice}</p>}
    </div>
  );
}
