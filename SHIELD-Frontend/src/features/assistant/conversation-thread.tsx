"use client";

import { ShieldCheck, Square, Volume2 } from "lucide-react";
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

/** Prompts that only prefill the composer; the user still sends them explicitly. */
const STARTER_PROMPTS = [
  "Chuyển tiền cho ",
  "Xem hóa đơn điện tháng này",
  "Đặt 2 vé xem phim tối nay",
] as const;

interface ConversationThreadProps {
  messages: ChatMessage[];
  pendingText: string | null;
  hint: string | null;
  seniorMode: boolean;
  speakingResponseId: string | null;
  onSelectContact: (contact: ContactOption) => void;
  onPlay: (responseId: string) => void;
  onInspect: (correlationId: string, summary: ShieldTraceSummary | null) => void;
  onPickStarter: (text: string) => void;
  renderResults: (message: ChatMessage, latestForDraft: boolean) => ReactNode;
}

const USER_BUBBLE =
  "ml-auto w-fit max-w-[85%] whitespace-pre-wrap break-words rounded-3xl bg-secondary px-4 py-2.5 leading-relaxed text-foreground dark:bg-muted";

export function ConversationThread({
  messages, pendingText, hint, seniorMode, speakingResponseId, onSelectContact, onPlay, onInspect, onPickStarter, renderResults,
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
    const anchors = thread.querySelectorAll("[data-scroll-anchor]");
    anchors[anchors.length - 1]?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [latestId, pendingText, hasMessages]);

  return (
    <div ref={threadRef} role="log" aria-label="Cuộc trò chuyện với S.H.I.E.L.D"
      className="min-w-0 space-y-6 py-4 md:py-6">
      {!hasMessages ? (
        <div className="grid min-h-[45dvh] place-content-center justify-items-center gap-5 px-2 text-center">
          <div className="space-y-2">
            <p className={cn("text-2xl font-semibold tracking-tight sm:text-[28px]", seniorMode && "text-[30px]")}>
              {hint ?? "Bạn muốn làm gì trong ví?"}
            </p>
            <p className="mx-auto max-w-[40ch] text-sm leading-relaxed text-muted-foreground">
              Chuyển tiền, xem hóa đơn hoặc tính khoản cần để dành. Mình sẽ hỏi thêm khi cần.
            </p>
          </div>
          {!hint && (
            <div className="flex flex-wrap justify-center gap-2">
              {STARTER_PROMPTS.map((prompt) => (
                <button key={prompt} type="button" onClick={() => onPickStarter(prompt)}
                  className={cn(
                    "min-h-10 rounded-full border border-border bg-card px-4 text-sm text-foreground transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
                    seniorMode && "min-h-12 text-base",
                  )}>
                  {prompt.trim()}
                </button>
              ))}
            </div>
          )}
        </div>
      ) : (
        <>
          {messages.map((message) => (
            <div key={message.id} data-message-role={message.role}>
              {message.role === "USER" ? (
                <div data-scroll-anchor className={cn(USER_BUBBLE, seniorMode && "text-lg")}>{message.text}</div>
              ) : (
                <AssistantRow>
                  <div data-scroll-anchor>
                    <AssistantMessage message={message} seniorMode={seniorMode}
                      latest={message.id === latestId && !pendingText} speaking={speakingResponseId === message.responseId}
                      onSelectContact={onSelectContact} onPlay={onPlay} onInspect={onInspect} />
                  </div>
                  {renderResults(message, Boolean(
                    message.draftId && latestReplyByDraft.get(message.draftId) === message.id,
                  ))}
                </AssistantRow>
              )}
            </div>
          ))}
          {pendingText && (
            <div className="space-y-6">
              <div className={cn(USER_BUBBLE, seniorMode && "text-lg")}>{pendingText}</div>
              <AssistantRow>
                <div data-testid="turn-progress-pill" data-scroll-anchor role="status" className="flex min-h-7 items-center gap-2 text-sm text-muted-foreground">
                  <span className="flex gap-1" aria-hidden="true">
                    {[0, 150, 300].map((delay) => (
                      <span key={delay} className="size-1.5 animate-pulse rounded-full bg-foreground/60 motion-reduce:animate-none"
                        style={{ animationDelay: `${delay}ms` }} />
                    ))}
                  </span>
                  Đang xử lý yêu cầu…
                </div>
              </AssistantRow>
            </div>
          )}
        </>
      )}
    </div>
  );
}

function AssistantRow({ children }: { children: ReactNode }) {
  return (
    <div className="flex gap-3">
      <span aria-hidden="true"
        className="mt-0.5 hidden size-7 shrink-0 place-items-center rounded-full bg-card text-foreground ring-1 ring-border md:grid">
        <ShieldCheck className="size-4" strokeWidth={1.9} />
      </span>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

function AssistantMessage({
  message, seniorMode, latest, speaking, onSelectContact, onPlay, onInspect,
}: Pick<ConversationThreadProps, "seniorMode" | "onSelectContact" | "onPlay" | "onInspect"> & {
  message: ChatMessage;
  latest: boolean;
  speaking: boolean;
}) {
  const { correlationId, responseId, shieldTraceSummary, reasonCode, contactOptions, riskSignals } = message;
  const inspect = correlationId ? () => onInspect(correlationId, shieldTraceSummary ?? null) : undefined;
  const play = responseId ? () => onPlay(responseId) : undefined;
  const blocked = message.outcome === "DECLINED" && PROTECTION_REASON_CODES.has(reasonCode ?? "");

  if (blocked) {
    return <BlockedShieldCard reasonCode={reasonCode} onInspectShield={inspect} onPlayTts={play} seniorMode={seniorMode} />;
  }

  const actionClass = cn(
    "size-9 rounded-lg p-0 text-muted-foreground hover:text-foreground",
    seniorMode && "size-12",
  );

  return (
    <div className={cn("space-y-3 break-words text-base leading-relaxed", seniorMode && "text-lg")}>
      <p className="whitespace-pre-wrap">{message.text}</p>
      {riskSignals?.length ? <RiskFrictionBanner signals={riskSignals} onPlayTts={play} seniorMode={seniorMode} /> : null}
      {contactOptions?.length ? (
        <div className="grid max-w-md gap-2">
          <p className="text-xs font-medium text-muted-foreground">Chọn người nhận</p>
          {contactOptions.map((contact) => (
            <Button key={contact.contactId} data-testid="contact-option-btn" variant="outline" disabled={!latest}
              className={cn("h-auto min-h-11 justify-start whitespace-normal break-all rounded-2xl text-left", seniorMode && "min-h-12")}
              onClick={() => onSelectContact(contact)}>
              {contact.displayName} <span className="text-muted-foreground">{contact.maskedAccount}</span>
            </Button>
          ))}
        </div>
      ) : null}
      {responseId && (
        <div className="-ml-2 flex items-center gap-0.5">
          {inspect && (
            <Button variant="ghost" data-testid="inspect-shield-btn" onClick={inspect}
              aria-label="Chi tiết bảo vệ" title="Chi tiết bảo vệ" className={actionClass}>
              <ShieldCheck className="size-4" aria-hidden="true" />
            </Button>
          )}
          <Button variant="ghost" data-testid="tts-play-btn" onClick={play}
            aria-label={speaking ? "Dừng đọc" : "Nghe phản hồi"} title={speaking ? "Dừng đọc" : "Nghe phản hồi"}
            className={actionClass}>
            {speaking ? <Square className="size-4" aria-hidden="true" /> : <Volume2 className="size-4" aria-hidden="true" />}
          </Button>
        </div>
      )}
    </div>
  );
}
