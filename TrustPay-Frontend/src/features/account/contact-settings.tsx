"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { UserRoundPlus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { trustPayClient } from "@/lib/api/client";

export function ContactSettings() {
  const queryClient = useQueryClient();
  const contacts = useQuery({ queryKey: ["contacts"], queryFn: () => trustPayClient.getContacts() });
  const [adding, setAdding] = useState(false);
  const [removal, setRemoval] = useState<{ contactId: string; displayName: string } | null>(null);
  const add = useMutation({
    mutationFn: trustPayClient.addContact,
    onSuccess: () => {
      setAdding(false);
      return queryClient.invalidateQueries({ queryKey: ["contacts"] });
    },
  });
  const remove = useMutation({
    mutationFn: trustPayClient.deleteContact,
    onSuccess: () => {
      setRemoval(null);
      return queryClient.invalidateQueries({ queryKey: ["contacts"] });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (add.isPending) return;
    const fields = new FormData(event.currentTarget);
    add.mutate({
      displayName: String(fields.get("displayName")).trim(),
      recipientEmail: String(fields.get("email")).trim(),
    });
  }

  return (
    <section id="contacts" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-[18px] font-semibold">Danh bạ</h2>
        <Button variant="outline" onClick={() => { add.reset(); setAdding(true); }}>
          <UserRoundPlus className="size-4" aria-hidden="true" /> Thêm người nhận
        </Button>
      </div>
      {contacts.isPending && <p role="status" className="text-sm text-muted-foreground">Đang tải danh bạ…</p>}
      {contacts.isError && <div className="space-y-2">
        <p role="alert" className="text-sm text-destructive">{contacts.error.message}</p>
        <Button variant="outline" onClick={() => void contacts.refetch()} disabled={contacts.isFetching}>Thử lại</Button>
      </div>}
      {contacts.data?.items.length === 0 && <p className="text-sm text-muted-foreground">Chưa có người nhận trong danh bạ.</p>}
      <ul className="divide-y divide-foreground/10 rounded-[24px] bg-card px-4 ring-1 ring-foreground/10 empty:hidden sm:px-5">
        {contacts.data?.items.map((contact) => (
          <li key={contact.contactId} className="flex items-center justify-between gap-3 py-3">
            <div className="min-w-0">
              <p className="break-words text-sm font-semibold">{contact.displayName}</p>
              <p className="text-xs text-muted-foreground">
                {contact.isTrustPayUser ? "Đã liên kết ví TrustPay" : "Người nhận mô phỏng"} · {contact.maskedAccount}
              </p>
            </div>
            <Button size="sm" variant="ghost" aria-label={`Xóa ${contact.displayName} ${contact.maskedAccount}`}
              onClick={() => { remove.reset(); setRemoval(contact); }}>
              Xóa
            </Button>
          </li>
        ))}
      </ul>

      <Dialog open={adding} onOpenChange={(open) => { if (!add.isPending) setAdding(open); }}>
        <DialogContent mobileSheet>
          <DialogHeader>
            <DialogTitle>Thêm người nhận</DialogTitle>
            <DialogDescription>Nhập email đã đăng ký TrustPay của người nhận.</DialogDescription>
          </DialogHeader>
          <form onSubmit={submit} className="space-y-4">
            <label className="block space-y-2 text-sm font-medium">
              <span>Tên gợi nhớ</span>
              <Input name="displayName" required maxLength={60} />
            </label>
            <label className="block space-y-2 text-sm font-medium">
              <span>Email người nhận</span>
              <Input name="email" type="email" required maxLength={120} />
            </label>
            {add.error && <p role="alert" className="text-sm text-destructive">{add.error.message}</p>}
            <Button type="submit" className="w-full" disabled={add.isPending}>{add.isPending ? "Đang thêm…" : "Thêm vào danh bạ"}</Button>
          </form>
        </DialogContent>
      </Dialog>
      <Dialog open={Boolean(removal)} onOpenChange={(open) => { if (!open && !remove.isPending) setRemoval(null); }}>
        <DialogContent mobileSheet>
          <DialogHeader>
            <DialogTitle>Xóa người nhận</DialogTitle>
            <DialogDescription>Xóa {removal?.displayName} khỏi danh bạ của bạn?</DialogDescription>
          </DialogHeader>
          {remove.error && <p role="alert" className="text-sm text-destructive">{remove.error.message}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" disabled={remove.isPending} onClick={() => setRemoval(null)}>Hủy</Button>
            <Button variant="destructive" disabled={!removal || remove.isPending}
              onClick={() => { if (removal) remove.mutate(removal.contactId); }}>
              {remove.isPending ? "Đang xóa…" : "Xóa người nhận"}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </section>
  );
}
