import { Wallet } from "lucide-react";

export function Brand() {
  return (
    <span className="inline-flex items-center gap-2.5 text-[19px] font-bold tracking-tight">
      <span className="grid size-9 place-items-center rounded-[13px] bg-accent text-accent-foreground">
        <Wallet aria-hidden="true" className="size-[18px]" strokeWidth={1.8} />
      </span>
      TrustPay
    </span>
  );
}
