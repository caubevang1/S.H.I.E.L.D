import { Wallet } from "lucide-react";
import { cn } from "@/lib/utils";

export function Brand({ inverted = false }: { inverted?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2.5 text-[19px] font-bold tracking-tight">
      <span
        className={cn(
          "grid size-9 place-items-center rounded-[13px]",
          inverted
            ? "bg-white text-[#111214]"
            : "bg-primary text-primary-foreground",
        )}
      >
        <Wallet aria-hidden="true" className="size-[18px]" strokeWidth={1.8} />
      </span>
      TrustPay
    </span>
  );
}
