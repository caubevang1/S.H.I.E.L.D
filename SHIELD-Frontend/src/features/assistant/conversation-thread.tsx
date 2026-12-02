"use client";

import { Loader2, ShieldCheck, Sparkles, Square, Volume2 } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { BlockedShieldCard, PROTECTION_REASON_CODES } from "@/features/shield/blocked-shield-card";
import { RiskFrictionBanner } from "@/features/shield/risk-friction-banner";
import type {
  AutopayProposal,
  ContactOption,
  MandateCheck,
  MandateExecution,
  RiskSignalDto,
  ShieldTraceSummary,
} from "@/lib/api/types";
import { cn } from "@/lib/utils";

export interface ChatMessage {
  id: string;
  role: "USER" | "ASSISTANT";
  text: string;
  responseId?: string;
  draftId?: string | null;
  correlationId?: string;
  outcome?: string;
  reasonCode?: string | null;
  contactOptions?: ContactOption[];
  riskSignals?: RiskSignalDto[];
  shieldTraceSummary?: ShieldTraceSummary | null;
  transactionId?: string;
  autopayProposal?: AutopayProposal;
  mandateExecution?: MandateExecution;
  mandateCheck?: MandateCheck;
}

interface ConversationThreadProps {
  messages: ChatMessage[];
  pendingText: string | null;
  hint: string | null;
  seniorMode: boolean;
  speakingResponseId: string | null;
  onSelectContact: (contact: ContactOption) => void;
  onPlay: (responseId: string) => void;
  onInspect: (correlationId: string, summary: ShieldTraceSummary | null) => void;
  renderResults: (message: ChatMessage, latestForDraft: boolean) => ReactNode;
}

export function ConversationThread({
  messages, pendingText, hint, seniorMode, speakingResponseId, onSelectContact, onPlay, onInspect, renderResults,
}: ConversationThreadProps) {
  const threadRef = useRef<HTMLDivElement>(null);
  const latestId = messages.at(-1)?.id;
  const hasMessages = Boolean(latestId || pendingText);
  const latestReplyByDraft = new Map<string, string>();
  for (const message of messages) {
    if (message.draftId) latestReplyByDraft.set(message.draftId, message.id);
  }

  useEffect(() => {
    const thread = threadRef.current;
    if (!thread || !hasMessages) return;
    thread.lastElementChild?.firstElementChild?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [latestId, pendingText, hasMessages]);

  return (
    <div ref={threadRef} role="log" aria-label="Cuộc trò chuyện với S.H.I.E.L.D"
      className="min-w-0 space-y-3 py-4 md:max-h-[min(62dvh,680px)] md:overflow-y-auto md:overscroll-contain md:px-5">
      {!hasMessages ? (
        <div className="grid min-h-60 place-content-center justify-items-center gap-3 px-3 py-6 text-center">
          <span className="grid size-12 place-items-center rounded-2xl bg-muted text-foreground ring-1 ring-border/70">
            <Sparkles className="size-6" aria-hidden="true" />
          </span>
          <p className={cn("max-w-[28ch] text-lg font-semibold tracking-tight", seniorMode && "text-xl")}>
            {hint ?? "Bạn muốn làm gì trong ví?"}
          </p>
          <p className="max-w-[36ch] text-sm leading-relaxed text-muted-foreground">
            Chuyển tiền, xem hóa đơn hoặc tính khoản cần để dành. Mình sẽ hỏi thêm khi cần.
          </p>
        </div>
      ) : (
        <>
          {messages.map((message) => (
            <div key={message.id} data-message-role={message.role}>
              <MessageBubble message={message} seniorMode={seniorMode}
                latest={message.id === latestId && !pendingText} speaking={speakingResponseId === message.responseId}
                onSelectContact={onSelectContact} onPlay={onPlay} onInspect={onInspect} />
              {message.role === "ASSISTANT" && renderResults(message, Boolean(
                message.draftId && latestReplyByDraft.get(message.draftId) === message.id,
              ))}
            </div>
          ))}
          {pendingText && (
            <div className="space-y-1.5">
              <div className="ml-auto w-fit max-w-[92%] whitespace-pre-wrap break-words rounded-[20px] rounded-br-md bg-primary px-3.5 py-2.5 text-primary-foreground shadow-xs">
                {pendingText}
              </div>
              <div data-testid="turn-progress-pill" className="flex items-center gap-2 p-2 text-sm text-muted-foreground">
                <Loader2 className="size-4 animate-spin text-foreground motion-reduce:animate-none" aria-hidden="true" />
                Đang xử lý yêu cầu…
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}

function MessageBubble({
  message, seniorMode, latest, speaking, onSelectContact, onPlay, onInspect,
}: Pick<ConversationThreadProps, "seniorMode" | "onSelectContact" | "onPlay" | "onInspect"> & {
  message: ChatMessage;
  latest: boolean;
  speaking: boolean;
}) {
  if (message.role === "USER") {
    return (
      <div className={cn("ml-auto w-fit max-w-[92%] whitespace-pre-wrap break-words rounded-[20px] rounded-br-md bg-primary px-3.5 py-2.5 leading-relaxed text-primary-foreground shadow-xs", seniorMode && "text-lg")}>
        {message.text}
      </div>
    );
  }

  const { correlationId, responseId, shieldTraceSummary, reasonCode, contactOptions, riskSignals } = message;
  const inspect = correlationId ? () => onInspect(correlationId, shieldTraceSummary ?? null) : undefined;
  const play = responseId ? () => onPlay(responseId) : undefined;
  const blocked = message.outcome === "DECLINED" && PROTECTION_REASON_CODES.has(reasonCode ?? "");

  if (blocked) {
    return <BlockedShieldCard reasonCode={reasonCode} onInspectShield={inspect} onPlayTts={play} seniorMode={seniorMode} />;
  }

  return (
    <div className={cn("w-fit max-w-[96%] space-y-3 break-words rounded-[20px] rounded-bl-md bg-muted/60 p-3.5 text-base leading-relaxed ring-1 ring-border/80 dark:bg-muted/40", seniorMode && "text-lg")}>
      <p className="whitespace-pre-wrap">{message.text}</p>
      {riskSignals?.length ? <RiskFrictionBanner signals={riskSignals} onPlayTts={play} seniorMode={seniorMode} /> : null}
      {contactOptions?.length ? (
        <div className="grid gap-2">
          <p className="text-xs font-medium text-muted-foreground">Chọn người nhận</p>
          {contactOptions.map((contact) => (
            <Button key={contact.contactId} data-testid="contact-option-btn" variant="outline" disabled={!latest}
              className={cn("h-auto min-h-11 justify-start whitespace-normal break-all text-left", seniorMode && "min-h-12")}
              onClick={() => onSelectContact(contact)}>
              {contact.displayName} <span className="text-muted-foreground">{contact.maskedAccount}</span>
            </Button>
          ))}
        </div>
      ) : null}
      {responseId && (
        <div className="flex flex-wrap gap-1">
          {inspect && (
            <Button variant="ghost" data-testid="inspect-shield-btn" onClick={inspect}
              className={cn("min-h-11 px-2 text-xs text-muted-foreground hover:text-foreground", seniorMode && "min-h-12 text-sm")}>
              <ShieldCheck className="size-4 text-foreground" aria-hidden="true" />
              Chi tiết bảo vệ
            </Button>
          )}
          <Button variant="ghost" data-testid="tts-play-btn" onClick={play}
            className={cn("min-h-11 px-2 text-xs text-muted-foreground hover:text-foreground", seniorMode && "min-h-12 text-sm")}>
            {speaking ? <Square className="size-4" aria-hidden="true" /> : <Volume2 className="size-4" aria-hidden="true" />}
            {speaking ? "Dừng đọc" : "Nghe phản hồi"}
          </Button>
        </div>
      )}
    </div>
  );
}
