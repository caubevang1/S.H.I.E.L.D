"use client";

import { useQueryClient } from "@tanstack/react-query";
import { LogOut } from "lucide-react";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { trustPayClient } from "@/lib/api/client";

export function SignOut() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const submitting = useRef(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function logout() {
    if (submitting.current) return;
    submitting.current = true;
    setPending(true);
    setError(null);
    try {
      await trustPayClient.logout();
      await queryClient.cancelQueries();
      queryClient.clear();
      router.replace("/login");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể đăng xuất. Vui lòng thử lại.");
      submitting.current = false;
      setPending(false);
    }
  }

  return (
    <div className="space-y-2">
      <Button type="button" variant="ghost" onClick={() => void logout()} disabled={pending}
        className="w-full justify-start px-1 text-destructive hover:text-destructive">
        <LogOut aria-hidden="true" className="size-4" />
        {pending ? "Đang đăng xuất…" : "Đăng xuất"}
      </Button>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    </div>
  );
}
