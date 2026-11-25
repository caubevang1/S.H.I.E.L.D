import { Suspense } from "react";
import { AssistantWorkspace } from "@/features/assistant/assistant-workspace";

export default function AssistantPage() {
  return (
    <Suspense fallback={<p role="status" className="text-sm text-muted-foreground">Đang tải trợ lý…</p>}>
      <AssistantWorkspace />
    </Suspense>
  );
}
