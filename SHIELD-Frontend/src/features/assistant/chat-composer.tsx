"use client";

import { ArrowUp, ChevronUp, Loader2, Mic, MicOff, X } from "lucide-react";
import { useLayoutEffect, useRef, type FormEvent, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import type { AssistantVoice, VoiceUiState } from "@/features/assistant/use-assistant-voice";
import { cn } from "@/lib/utils";

export const CHAT_INPUT_ID = "assistant-chat-input";

const VOICE_STATUS_LABELS: Partial<Record<VoiceUiState, string>> = {
  REQUESTING_PERMISSION: "Đang xin quyền micro…",
  RECORDING: "Đang ghi âm",
  TRANSCRIBING: "Đang chuyển giọng nói thành chữ…",
  TRANSCRIPT_REVIEW: "Kiểm tra nội dung nhận dạng trước khi gửi",
  SPEAKING: "Đang phát giọng tổng hợp",
};

export function AssistantDockSpace({ children, reviewTarget }: { children: ReactNode; reviewTarget: string | null }) {
  const space = useRef<HTMLDivElement>(null);
  // Measure the review link before scrolling to a newly loaded draft.
  useLayoutEffect(() => {
    const element = space.current;
    const dock = element?.firstElementChild;
    const workspace = element?.closest<HTMLElement>(".assistant-workspace");
    if (!dock || !workspace) return;

    const measure = () => workspace.style.setProperty("--assistant-dock-height", `${dock.getBoundingClientRect().height}px`);

    const observer = new ResizeObserver(measure);
    observer.observe(dock);
    measure();
    return () => {
      observer.disconnect();
      workspace.style.removeProperty("--assistant-dock-height");
    };
  }, [reviewTarget]);
  return <div ref={space} className="md:contents">{children}</div>;
}

interface ChatComposerProps {
  text: string;
  seniorMode: boolean;
  pending: boolean;
  reviewTarget: string | null;
  voice: AssistantVoice;
  onTextChange: (text: string) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
}

export function ChatComposer({
  text, seniorMode, pending, reviewTarget, voice, onTextChange, onSubmit,
}: ChatComposerProps) {
  const { voiceState, voiceError, sttQuotaExhausted } = voice;
  const recording = voiceState === "RECORDING";
  const processing = voiceState === "REQUESTING_PERMISSION" || voiceState === "TRANSCRIBING";
  const canCancelVoice = recording || processing || voiceState === "TRANSCRIPT_REVIEW";

  return (
    <div className="assistant-dock fixed inset-x-0 z-20 px-4 pt-2 pb-2.5 md:sticky md:bottom-0 md:px-0 md:pt-6 md:pb-4">
      <div className="mx-auto max-w-3xl space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-x-3 px-2 text-xs font-medium text-muted-foreground [&:has(>p:empty):not(:has(button))]:hidden">
          <p data-testid="voice-live-status" aria-live="polite" className="empty:hidden">
            {VOICE_STATUS_LABELS[voiceState]}
          </p>
          {canCancelVoice && (
            <Button type="button" variant="ghost" size="sm" data-testid="voice-cancel-btn"
              className={cn("ml-auto min-h-11 gap-1 px-2", seniorMode && "min-h-12")} onClick={voice.handleCancelVoice}>
              <X className="size-4" aria-hidden="true" /> Bỏ
            </Button>
          )}
        </div>
        {voiceError || sttQuotaExhausted ? (
          <p role="alert" data-testid="voice-error-banner" className="rounded-xl bg-warning/10 px-3 py-2 text-xs text-warning">
            {voiceError ?? "Đã hết lượt ghi âm. Bạn có thể tiếp tục bằng chữ."}
          </p>
        ) : null}
        {reviewTarget && (
          <a href={`#${reviewTarget}`} className="flex min-h-11 items-center gap-1.5 rounded-2xl bg-secondary px-4 text-sm font-semibold text-foreground ring-1 ring-border/80">
            Xem lại giao dịch <ChevronUp className="ml-auto size-4" aria-hidden="true" />
          </a>
        )}

        <form onSubmit={onSubmit}
          className="flex items-center gap-1.5 rounded-[28px] border border-border bg-card p-1.5 shadow-sm transition-shadow focus-within:border-input focus-within:shadow-md">
          {recording ? (
            <Button key="voice-stop" type="button" aria-label="Dừng ghi âm" variant="destructive"
              data-testid="voice-stop-btn" className={cn("h-10 min-w-10 shrink-0 rounded-full px-2.5", seniorMode && "h-12 min-w-12")}
              onClick={voice.stopFromButton}>
              <MicOff aria-hidden="true" /><span className="text-xs">{voice.recordSeconds}s</span>
            </Button>
          ) : (
            <Button key="voice-record" type="button" aria-label="Ghi âm bằng micro" variant="ghost"
              aria-describedby="voice-disclosure" data-testid="voice-record-btn"
              className={cn("size-10 shrink-0 touch-none rounded-full px-0 text-muted-foreground hover:text-foreground", seniorMode && "size-12")}
              disabled={sttQuotaExhausted || processing || pending}
              onPointerDown={(event) => {
                if (event.isPrimary && event.button === 0) voice.startPress();
              }}
              onClick={(event) => { if (event.detail === 0) voice.startFromKeyboard(); }}>
              {processing ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : <Mic aria-hidden="true" />}
            </Button>
          )}
          <input id={CHAT_INPUT_ID} data-testid="chat-input" value={text}
            onChange={(event) => onTextChange(event.target.value)}
            aria-label="Yêu cầu của bạn" placeholder="Hỏi S.H.I.E.L.D…" enterKeyHint="send" readOnly={pending}
            autoComplete="off" maxLength={2000}
            className={cn(
              "h-10 min-w-0 flex-1 bg-transparent px-1 text-base text-foreground outline-none placeholder:text-muted-foreground",
              seniorMode && "h-12 text-lg",
            )} />
          <Button type="submit" data-testid="chat-send-btn" aria-label="Gửi yêu cầu"
            className={cn("size-10 shrink-0 rounded-full px-0", seniorMode && "size-12")} disabled={!text.trim() || pending}>
            {pending ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : <ArrowUp className="size-5" aria-hidden="true" />}
          </Button>
        </form>
        <p id="voice-disclosure" className="px-2 text-center text-[11px] leading-relaxed text-muted-foreground">
          Ghi âm để nhận dạng lời nói. Phản hồi có thể được đọc bằng giọng tổng hợp. Chỉ nhập PIN khi xác nhận.
        </p>
      </div>
    </div>
  );
}
