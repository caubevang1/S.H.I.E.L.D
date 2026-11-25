"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { sessionQueryKey, useCurrentUser } from "@/features/account/session";
import { trustPayClient } from "@/lib/api/client";

export function AuthForm({ register = false }: { register?: boolean }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const session = useCurrentUser();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submitting = useRef(false);

  const signedIn = Boolean(session.data?.isRegistered);
  useEffect(() => {
    if (signedIn) router.replace("/");
  }, [signedIn, router]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const email = String(fields.get("email")).trim();
    const password = String(fields.get("password"));
    submitting.current = true;
    setPending(true);
    setError(null);
    try {
      const result = register
        ? await trustPayClient.register({
            email,
            password,
            displayName: String(fields.get("displayName")).trim(),
            pin: String(fields.get("pin")),
          })
        : await trustPayClient.login({ email, password });
      form.reset();
      await queryClient.cancelQueries();
      queryClient.clear();
      queryClient.setQueryData(sessionQueryKey, result.user);
      router.replace("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể tiếp tục. Vui lòng thử lại.");
    } finally {
      submitting.current = false;
      setPending(false);
    }
  }

  return (
    <div className="w-full max-w-[25rem] space-y-6">
      <header className="space-y-1.5">
        <h1 className="text-[28px] font-bold tracking-tight text-foreground">{register ? "Tạo tài khoản" : "Đăng nhập"}</h1>
        <p className="text-sm leading-relaxed text-muted-foreground">
          {register ? "Tạo tài khoản để mở ví và dùng Trợ lý AI." : "Dùng email đã đăng ký TrustPay."}
        </p>
      </header>
      <form onSubmit={handleSubmit} className="space-y-4">
        {register && (
          <label className="block space-y-2 text-sm font-medium">
            <span>Tên hiển thị</span>
            <Input name="displayName" autoComplete="name" required minLength={2} maxLength={80} className="h-11" />
          </label>
        )}
        <label className="block space-y-2 text-sm font-medium">
          <span>Email</span>
          <Input name="email" type="email" autoComplete="username" required maxLength={120} className="h-11" />
        </label>
        <label className="block space-y-2 text-sm font-medium">
          <span>Mật khẩu</span>
          <Input name="password" type="password" autoComplete={register ? "new-password" : "current-password"}
            minLength={register ? 8 : undefined} maxLength={128} required className="h-11" />
          {register && <span className="text-xs text-muted-foreground">Ít nhất 8 ký tự.</span>}
        </label>
        {register && (
          <label className="block space-y-2 text-sm font-medium">
            <span>Mã PIN thanh toán</span>
            <Input name="pin" type="password" inputMode="numeric" pattern="[0-9]{6}" maxLength={6}
              autoComplete="off" required className="h-11" />
            <span className="text-xs text-muted-foreground">6 chữ số dùng để xác nhận giao dịch trong ví.</span>
          </label>
        )}
        {error && <p role="alert" className="rounded-xl bg-destructive/10 p-3 text-sm text-destructive">{error}</p>}
        <Button type="submit" size="lg" className="w-full" disabled={pending || signedIn}>
          {pending ? "Đang xử lý…" : register ? "Đăng ký" : "Đăng nhập"}
        </Button>
      </form>
      <p className="text-sm text-muted-foreground">
        {register ? "Đã có tài khoản? " : "Chưa có tài khoản? "}
        <Link href={register ? "/login" : "/register"} className="inline-flex min-h-11 items-center font-semibold text-accent underline-offset-4 hover:underline">
          {register ? "Đăng nhập" : "Đăng ký"}
        </Link>
      </p>
    </div>
  );
}
