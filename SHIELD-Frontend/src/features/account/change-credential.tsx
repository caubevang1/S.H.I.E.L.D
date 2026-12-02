"use client";

import { ChevronRight, KeyRound, LockKeyhole } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { trustPayClient } from "@/lib/api/client";

export function ChangeCredential({ kind }: { kind: "password" | "pin" }) {
  const isPin = kind === "pin";
  const Icon = isPin ? KeyRound : LockKeyhole;
  const name = isPin ? "mã PIN" : "mật khẩu";
  const title = `Đổi ${name}`;
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [updated, setUpdated] = useState(false);
  const submitting = useRef(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const current = String(fields.get("current"));
    const next = String(fields.get("next"));
    submitting.current = true;
    setPending(true);
    setError(null);
    try {
      if (isPin) {
        await trustPayClient.changePin({ currentPin: current, newPin: next });
      } else {
        await trustPayClient.changePassword({ currentPassword: current, newPassword: next });
      }
      form.reset();
      setOpen(false);
      setUpdated(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : `Không thể đổi ${name}.`);
    } finally {
      submitting.current = false;
      setPending(false);
    }
  }

  const inputProps = { type: "password", required: true, maxLength: isPin ? 6 : 128 } as const;
  return (
    <div className="space-y-2">
      <Dialog open={open} onOpenChange={(next) => {
        if (submitting.current) return;
        setOpen(next);
        setError(null);
        setUpdated(false);
      }}>
        <DialogTrigger render={<Button variant="ghost" className="min-h-12 w-full justify-start rounded-xl px-1" />}>
          <Icon className="size-4 text-foreground" aria-hidden="true" />
          {title}
          <ChevronRight className="ml-auto size-4 text-muted-foreground" aria-hidden="true" />
        </DialogTrigger>
        <DialogContent mobileSheet>
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription>{isPin ? "Mã PIN gồm đúng 6 chữ số." : "Mật khẩu mới có ít nhất 8 ký tự."}</DialogDescription>
          </DialogHeader>
          <form onSubmit={submit} className="space-y-4">
            <label className="block space-y-2 text-sm font-medium">
              <span>{isPin ? "Mã PIN hiện tại" : "Mật khẩu hiện tại"}</span>
              <Input {...inputProps} name="current" autoComplete={isPin ? "off" : "current-password"}
                inputMode={isPin ? "numeric" : undefined} pattern={isPin ? "[0-9]{6}" : undefined} />
            </label>
            <label className="block space-y-2 text-sm font-medium">
              <span>{isPin ? "Mã PIN mới" : "Mật khẩu mới"}</span>
              <Input {...inputProps} name="next" autoComplete={isPin ? "off" : "new-password"}
                inputMode={isPin ? "numeric" : undefined} pattern={isPin ? "[0-9]{6}" : undefined} minLength={isPin ? 6 : 8} />
            </label>
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            <Button type="submit" className="w-full" disabled={pending}>{pending ? "Đang lưu…" : "Lưu thay đổi"}</Button>
          </form>
        </DialogContent>
      </Dialog>
      {updated && <p role="status" className="text-sm text-muted-foreground">Đã đổi {name}.</p>}
    </div>
  );
}
