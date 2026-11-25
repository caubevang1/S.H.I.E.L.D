"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Accessibility,
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Mic,
  MicOff,
  Pencil,
  RefreshCw,
  Send,
  ShieldCheck,
  Square,
  Volume2,
  X,
} from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { BlockedShieldCard, PROTECTION_REASON_CODES } from "@/features/shield/blocked-shield-card";
import { RiskFrictionBanner } from "@/features/shield/risk-friction-banner";
import { ShieldGlassBoxDrawer } from "@/features/shield/shield-glassbox-drawer";
import { JudgeMissionBar } from "@/features/steward/judge-mission-bar";
import { SpendingPlanCard } from "@/features/steward/spending-plan-card";
import { TransactionReceiptCard } from "@/features/transactions/transaction-receipt-card";
import { trustPayClient } from "@/lib/api/client";
import { TrustPayApiError, mapReasonToVietnamese } from "@/lib/api/errors";
import type {
  ConfirmationResult,
  ContactOption,
  DraftData,
  ReceiptDto,
  RiskSignalDto,
  ShieldTraceSummary,
  SpendingPlanView,
  UiConfirmationState,
} from "@/lib/api/types";
import { formatOperationLabel, formatUtcToVnTime, formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

type VoiceUiState =
  | "IDLE"
  | "REQUESTING_PERMISSION"
  | "RECORDING"
  | "TRANSCRIBING"
  | "TRANSCRIPT_REVIEW"
  | "THINKING"
  | "SPEAKING"
  | "ERROR";

interface ChatMessage {
  id: string;
  role: "USER" | "ASSISTANT";
  text: string;
  responseId?: string;
  correlationId?: string;
  outcome?: string;
  reasonCode?: string | null;
  contactOptions?: ContactOption[];
  riskSignals?: RiskSignalDto[];
  shieldTraceSummary?: ShieldTraceSummary | null;
}

interface RecoveryTracker {
  operation: DraftData["operation"];
  draftId: string;
  draftVersion: number;
  idempotencyKey: string;
  transactionId: string | null;
  uiState: UiConfirmationState;
  reasonCode: string | null;
  detailMessage: string;
}

const SUGGESTED_PROMPTS = [
  "Chuyển cho mẹ 500 nghìn",
  "Chuyển cho Minh 200 nghìn",
  "Thanh toán tiền điện tháng này",
  "Đặt 2 vé xem phim dưới 400 nghìn",
  "Tiền điện tháng này có tăng không?",
];

const VOICE_STATUS_LABELS: Record<VoiceUiState, string> = {
  IDLE: "Sẵn sàng nhập chữ hoặc nói",
  REQUESTING_PERMISSION: "Đang xin quyền micro...",
  RECORDING: "Đang ghi âm (nhấn Dừng, thả nút giữ hoặc Esc)",
  TRANSCRIBING: "Đang chuyển giọng nói thành chữ...",
  TRANSCRIPT_REVIEW: "Kiểm tra lại transcript trước khi Gửi",
  THINKING: "Đang tra số dư & AgentShield đang xác minh...",
  SPEAKING: "Đang phát giọng tổng hợp",
  ERROR: "Chế độ nhập chữ dự phòng đang sẵn sàng",
};

function reconcilePlanWithConfirmedReceipt(
  plan: SpendingPlanView | null,
  receipt: ReceiptDto | null
): SpendingPlanView | null {
  if (!plan || !receipt) {
    return plan;
  }
  const nextBalance = Math.max(0, plan.balanceVnd - receipt.totalVnd);
  const nextPaid = plan.paidSessionVnd + receipt.totalVnd;
  const nextAvailable = Math.max(0, nextBalance - plan.reservedVnd);
  const receiptRecNorm = receipt.recipient.displayName.trim().toLowerCase();

  let matchedOne = false;
  const nextItems = plan.items.map((item) => {
    if (matchedOne || item.status === "PAID") {
      return item;
    }
    if (receipt.operation === "PAY_BILL" && item.kind === "PAY_BILL") {
      matchedOne = true;
      return { ...item, status: "PAID" as const, transactionId: receipt.transactionId };
    }
    if (
      receipt.operation === "TRANSFER" &&
      item.kind === "TRANSFER" &&
      item.recipientName.trim().toLowerCase() === receiptRecNorm &&
      item.amountVnd === receipt.totalVnd
    ) {
      matchedOne = true;
      return { ...item, status: "PAID" as const, transactionId: receipt.transactionId };
    }
    return item;
  });

  const nextPlannedUnpaid = nextItems
    .filter((i) => i.status !== "PAID")
    .reduce((acc, i) => acc + i.amountVnd, 0);
  const nextShortfall = Math.max(0, nextPlannedUnpaid - nextAvailable);
  const nextProjected = Math.max(0, nextAvailable - nextPlannedUnpaid);

  return {
    ...plan,
    balanceVnd: nextBalance,
    paidSessionVnd: nextPaid,
    availableNowVnd: nextAvailable,
    plannedUnpaidVnd: nextPlannedUnpaid,
    shortfallVnd: nextShortfall,
    projectedRemainingVnd: nextProjected,
    items: nextItems,
    segments: {
      ...plan.segments,
      paidSessionVnd: nextPaid,
      plannedUnpaidVnd: nextPlannedUnpaid,
      projectedRemainingVnd: nextProjected,
      shortfallVnd: nextShortfall,
    },
  };
}

function sleepWithSignal(ms: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) {
    return Promise.reject(new DOMException("Aborted", "AbortError"));
  }
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      window.clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

function AssistantWorkspaceInner() {
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();

  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [composerText, setComposerText] = useState(() => searchParams.get("prompt") ?? "");
  const [pendingTurnText, setPendingTurnText] = useState<string | null>(null);
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);
  const [spendingPlan, setSpendingPlan] = useState<SpendingPlanView | null>(null);

  // Senior Accessibility Mode (UP-13)
  const [seniorMode, setSeniorMode] = useState(false);

  // Glass-Box Inspector Drawer (UP-07)
  const [glassBoxOpen, setGlassBoxOpen] = useState(false);
  const [glassBoxTarget, setGlassBoxTarget] = useState<{
    correlationId: string | null;
    summary: ShieldTraceSummary | null;
  }>({ correlationId: null, summary: null });

  // Voice anti-race & cleanup refs (Doc 13 §13.2.3 + UP-02 hold/tap/barge-in)
  const [voiceState, setVoiceState] = useState<VoiceUiState>("IDLE");
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [recordSeconds, setRecordSeconds] = useState(0);
  const [autoReadEnabled, setAutoReadEnabled] = useState(false);
  const [sttQuotaExhausted, setSttQuotaExhausted] = useState(false);
  const voiceRevisionRef = useRef(0);
  const sttAbortRef = useRef<AbortController | null>(null);
  const ttsAbortRef = useRef<AbortController | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const ttsAudioRef = useRef<HTMLAudioElement | null>(null);
  const ttsBlobUrlRef = useRef<string | null>(null);
  const [speakingResponseId, setSpeakingResponseId] = useState<string | null>(null);
  const holdStartMsRef = useRef<number | null>(null);
  const startedThisPressRef = useRef(false);

  // Draft edit, cancel, plan guardrail, network drop & Demo PIN dialog states
  const [editOpen, setEditOpen] = useState(false);
  const [editContactId, setEditContactId] = useState("");
  const [editAmount, setEditAmount] = useState("");
  const [editCartItems, setEditCartItems] = useState<
    Array<{ itemId: string; displayName: string; unitPriceVnd: number; quantity: number }>
  >([]);
  const [editNote, setEditNote] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const [draftActionError, setDraftActionError] = useState<string | null>(null);
  const [planBreachAckKey, setPlanBreachAckKey] = useState<string | null>(null);
  const [pinDialogOpen, setPinDialogOpen] = useState(false);
  const [demoPin, setDemoPin] = useState("");
  const [simulateNetworkDrop, setSimulateNetworkDrop] = useState(false);
  const [confirmError, setConfirmError] = useState<string | null>(null);
  const [recovery, setRecovery] = useState<RecoveryTracker | null>(null);
  const [isPollingRecovery, setIsPollingRecovery] = useState(false);
  const [confirmedResult, setConfirmedResult] = useState<ConfirmationResult | null>(null);
  const [resettingMission, setResettingMission] = useState(false);

  const recoveryAbortRef = useRef<AbortController | null>(null);
  const recoveryInFlightRef = useRef(false);
  const confirmSubmittingRef = useRef(false);
  const recoveryRef = useRef<RecoveryTracker | null>(null);
  const isMountedRef = useRef(true);
  const recordTimerRef = useRef<number | null>(null);
  const pendingPinRef = useRef<string>("");

  function updateRecovery(next: RecoveryTracker | null) {
    recoveryRef.current = next;
    setRecovery(next);
  }

  function isUnresolvedRecovery(tracker: RecoveryTracker | null): boolean {
    return Boolean(tracker && (tracker.uiState === "PENDING" || tracker.uiState === "UNKNOWN"));
  }

  const draftQuery = useQuery({
    queryKey: ["draft", activeDraftId],
    queryFn: () => trustPayClient.getDraft(activeDraftId!),
    enabled: Boolean(activeDraftId),
  });

  const contactsQuery = useQuery({
    queryKey: ["contacts"],
    queryFn: () => trustPayClient.getContacts(),
  });

  const activeDraft = draftQuery.data;
  const activeDraftAckKey = activeDraft ? `${activeDraft.draftId}:${activeDraft.version}` : null;
  const planBreachAck = activeDraftAckKey !== null && planBreachAckKey === activeDraftAckKey;

  function abortRecoveryPolling() {
    recoveryAbortRef.current?.abort();
    recoveryAbortRef.current = null;
    recoveryInFlightRef.current = false;
    setIsPollingRecovery(false);
  }

  const clearRecordTimer = useCallback(() => {
    if (recordTimerRef.current !== null) {
      window.clearInterval(recordTimerRef.current);
      recordTimerRef.current = null;
    }
  }, []);

  const stopActiveMediaResources = useCallback(() => {
    clearRecordTimer();
    const recorder = mediaRecorderRef.current;
    if (recorder) {
      recorder.ondataavailable = null;
      recorder.onstop = null;
      if (recorder.state === "recording") {
        try {
          recorder.stop();
        } catch {
          // Ignore recorder stop errors during teardown.
        }
      }
      mediaRecorderRef.current = null;
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((t) => t.stop());
      mediaStreamRef.current = null;
    }
    audioChunksRef.current = [];
    setRecordSeconds(0);
  }, [clearRecordTimer]);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      voiceRevisionRef.current += 1;
      abortRecoveryPolling();
      sttAbortRef.current?.abort();
      sttAbortRef.current = null;
      stopActiveMediaResources();
      ttsAbortRef.current?.abort();
      ttsAbortRef.current = null;
      if (ttsAudioRef.current) {
        ttsAudioRef.current.pause();
        ttsAudioRef.current = null;
      }
      if (ttsBlobUrlRef.current) {
        URL.revokeObjectURL(ttsBlobUrlRef.current);
        ttsBlobUrlRef.current = null;
      }
      pendingPinRef.current = "";
    };
  }, [stopActiveMediaResources]);

  useEffect(() => {
    if (
      voiceState !== "REQUESTING_PERMISSION" &&
      voiceState !== "RECORDING" &&
      voiceState !== "TRANSCRIBING" &&
      voiceState !== "TRANSCRIPT_REVIEW"
    ) {
      return;
    }
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        voiceRevisionRef.current += 1;
        sttAbortRef.current?.abort();
        sttAbortRef.current = null;
        stopActiveMediaResources();
        setComposerText("");
        setVoiceState("IDLE");
        setVoiceError(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [voiceState, stopActiveMediaResources]);

  useEffect(() => {
    if (voiceState !== "RECORDING") {
      clearRecordTimer();
      return;
    }
    recordTimerRef.current = window.setInterval(() => {
      setRecordSeconds((prev) => {
        if (prev + 1 >= 30) {
          clearRecordTimer();
          if (mediaRecorderRef.current?.state === "recording") {
            mediaRecorderRef.current.stop();
          }
          return 30;
        }
        return prev + 1;
      });
    }, 1000);
    return () => clearRecordTimer();
  }, [voiceState, clearRecordTimer]);

  function stopTtsPlayback() {
    ttsAbortRef.current?.abort();
    ttsAbortRef.current = null;
    if (ttsAudioRef.current) {
      ttsAudioRef.current.pause();
      ttsAudioRef.current = null;
    }
    if (ttsBlobUrlRef.current) {
      URL.revokeObjectURL(ttsBlobUrlRef.current);
      ttsBlobUrlRef.current = null;
    }
    setSpeakingResponseId(null);
    setVoiceState((prev) => (prev === "SPEAKING" ? "IDLE" : prev));
  }

  function bumpVoiceRevisionAndAbort(stopMedia = true) {
    voiceRevisionRef.current += 1;
    sttAbortRef.current?.abort();
    sttAbortRef.current = null;
    if (stopMedia) {
      stopActiveMediaResources();
    }
  }

  async function ensureConversationId(): Promise<string> {
    if (conversationId) {
      return conversationId;
    }
    const created = await trustPayClient.createConversation();
    setConversationId(created.conversationId);
    return created.conversationId;
  }

  function applyConfirmedSuccess(result: ConfirmationResult) {
    setConfirmedResult(result);
    setSpendingPlan((prev) => reconcilePlanWithConfirmedReceipt(prev, result.receipt));
    updateRecovery(null);
    setPinDialogOpen(false);
    setDemoPin("");
    setSimulateNetworkDrop(false);
    pendingPinRef.current = "";
    setEditOpen(false);
    void queryClient.invalidateQueries({ queryKey: ["wallet"] });
    void queryClient.invalidateQueries({ queryKey: ["draft", result.draftId] });
    void queryClient.invalidateQueries({ queryKey: ["transactions"] });
    void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
  }

  async function syncCommittedReceiptFromDraft(draftId: string) {
    try {
      const latest = await trustPayClient.getDraft(draftId);
      queryClient.setQueryData(["draft", draftId], latest);
      if (latest.status === "SUCCEEDED" && latest.transactionId) {
        const tx = await trustPayClient.getTransaction(latest.transactionId);
        applyConfirmedSuccess({
          operation: latest.operation,
          draftId: latest.draftId,
          draftVersion: latest.version,
          status: "SUCCEEDED",
          transactionId: tx.transactionId,
          reasonCode: null,
          receipt: tx.receipt,
        });
      }
    } catch {
      void queryClient.invalidateQueries({ queryKey: ["draft", draftId] });
    }
  }

  const sendTurnMutation = useMutation({
    mutationFn: async (params: { text: string; selectedContactId?: string }) => {
      const cid = await ensureConversationId();
      return trustPayClient.sendMessage(cid, {
        text: params.text,
        selectedContactId: params.selectedContactId,
      });
    },
    onMutate: (variables) => {
      setPendingTurnText(variables.text);
      setVoiceState("THINKING");
      setVoiceError(null);
    },
    onSuccess: (res, variables) => {
      setPendingTurnText(null);
      setMessages((prev) => [
        ...prev,
        { id: crypto.randomUUID(), role: "USER", text: variables.text },
        {
          id: res.responseId,
          role: "ASSISTANT",
          text: res.answer,
          responseId: res.responseId,
          correlationId: res.correlationId,
          outcome: res.outcome,
          reasonCode: res.reasonCode,
          contactOptions: res.contactOptions,
          riskSignals: res.riskSignals ?? [],
          shieldTraceSummary: res.shieldTraceSummary ?? null,
        },
      ]);
      if (res.spendingPlan !== undefined) {
        setSpendingPlan(res.spendingPlan ?? null);
      }
      setComposerText("");
      if (res.outcome === "DRAFT_READY" && res.draftId) {
        setActiveDraftId(res.draftId);
        setConfirmedResult(null);
        setDraftActionError(null);
        setEditError(null);
        setPlanBreachAckKey(null);
        // §6.2 / R1-01: Preserve PENDING/UNKNOWN tracker and lookup key across subsequent chat drafts.
        if (!isUnresolvedRecovery(recoveryRef.current)) {
          abortRecoveryPolling();
          updateRecovery(null);
        }
        void queryClient.invalidateQueries({ queryKey: ["draft", res.draftId] });
      }
      void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
      if (autoReadEnabled) {
        void handlePlayTts(res.responseId);
      } else {
        setVoiceState("IDLE");
      }
    },
    onError: (err) => {
      // Keep composerText so user can retry manually; never auto-retry.
      setPendingTurnText(null);
      setVoiceState("ERROR");
      setVoiceError(err instanceof Error ? err.message : "Không thể gửi yêu cầu.");
    },
  });

  function submitPromptText(rawText: string) {
    const trimmed = rawText.trim();
    if (!trimmed || sendTurnMutation.isPending) {
      return;
    }
    stopTtsPlayback();
    bumpVoiceRevisionAndAbort();
    sendTurnMutation.mutate({ text: trimmed });
  }

  function handleSendText(e?: React.FormEvent) {
    e?.preventDefault();
    submitPromptText(composerText);
  }

  async function handleMissionReset() {
    setResettingMission(true);
    try {
      stopTtsPlayback();
      bumpVoiceRevisionAndAbort(true);
      abortRecoveryPolling();
      await trustPayClient.resetSession();
      queryClient.clear();
      setConversationId(null);
      setMessages([]);
      setComposerText("");
      setPendingTurnText(null);
      setActiveDraftId(null);
      setSpendingPlan(null);
      setConfirmedResult(null);
      updateRecovery(null);
      setGlassBoxOpen(false);
      setGlassBoxTarget({ correlationId: null, summary: null });
      setPinDialogOpen(false);
      setDemoPin("");
      pendingPinRef.current = "";
      setSimulateNetworkDrop(false);
      setPlanBreachAckKey(null);
      setSttQuotaExhausted(false);
      setVoiceState("IDLE");
      setVoiceError(null);
      await queryClient.invalidateQueries();
    } finally {
      setResettingMission(false);
    }
  }

  async function handleStartRecording() {
    if (
      sttQuotaExhausted ||
      voiceState === "REQUESTING_PERMISSION" ||
      voiceState === "RECORDING" ||
      voiceState === "TRANSCRIBING"
    ) {
      return;
    }
    // Barge-in: immediately interrupt TTS when user starts mic
    stopTtsPlayback();
    bumpVoiceRevisionAndAbort();
    setVoiceError(null);

    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      setVoiceState("ERROR");
      setVoiceError("Trình duyệt chưa hỗ trợ thu âm WebM/Opus. Vui lòng nhập bằng chữ.");
      return;
    }

    const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? "audio/webm;codecs=opus"
      : MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : "";
    if (!mimeType) {
      setVoiceState("ERROR");
      setVoiceError("Thiết bị không hỗ trợ codec WebM/Opus. Vui lòng nhập bằng chữ.");
      return;
    }

    const capturedRevision = voiceRevisionRef.current;
    setVoiceState("REQUESTING_PERMISSION");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!isMountedRef.current || capturedRevision !== voiceRevisionRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      mediaStreamRef.current = stream;
      audioChunksRef.current = [];
      const recorder = new MediaRecorder(stream, { mimeType });
      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) {
          audioChunksRef.current.push(ev.data);
        }
      };

      recorder.onstop = async () => {
        clearRecordTimer();
        stream.getTracks().forEach((t) => t.stop());
        if (mediaStreamRef.current === stream) {
          mediaStreamRef.current = null;
        }
        if (mediaRecorderRef.current === recorder) {
          mediaRecorderRef.current = null;
        }
        if (!isMountedRef.current || capturedRevision !== voiceRevisionRef.current) {
          audioChunksRef.current = [];
          return;
        }
        const blob = new Blob(audioChunksRef.current, { type: mimeType });
        audioChunksRef.current = [];
        if (blob.size === 0) {
          setVoiceState("IDLE");
          return;
        }
        setVoiceState("TRANSCRIBING");
        const controller = new AbortController();
        sttAbortRef.current = controller;
        try {
          const stt = await trustPayClient.transcribeAudio(blob, controller.signal);
          if (!isMountedRef.current || capturedRevision !== voiceRevisionRef.current) {
            return;
          }
          // VO-01: Populate editable review box; NEVER auto-submit.
          setComposerText(stt.transcript);
          setVoiceState("TRANSCRIPT_REVIEW");
        } catch (err) {
          if (err instanceof DOMException && err.name === "AbortError") {
            return;
          }
          if (!isMountedRef.current || capturedRevision !== voiceRevisionRef.current) {
            return;
          }
          if (err instanceof TrustPayApiError && err.code === "STT_QUOTA_EXHAUSTED") {
            setSttQuotaExhausted(true);
          }
          setVoiceState("ERROR");
          setVoiceError(
            err instanceof Error ? err.message : "Không nhận dạng được giọng nói. Hãy gõ chữ."
          );
        }
      };

      recorder.start();
      setRecordSeconds(0);
      setVoiceState("RECORDING");
    } catch {
      if (!isMountedRef.current || capturedRevision !== voiceRevisionRef.current) {
        return;
      }
      setVoiceState("ERROR");
      setVoiceError("Không được cấp quyền micro. Bạn vẫn có thể gõ yêu cầu bằng chữ.");
    }
  }

  const handleStopRecording = useCallback(() => {
    clearRecordTimer();
    holdStartMsRef.current = null;
    startedThisPressRef.current = false;
    if (mediaRecorderRef.current?.state === "recording") {
      mediaRecorderRef.current.stop();
    }
  }, [clearRecordTimer]);

  useEffect(() => {
    const onGlobalPointerUp = () => {
      const start = holdStartMsRef.current;
      holdStartMsRef.current = null;
      if (start !== null && Date.now() - start >= 350 && mediaRecorderRef.current?.state === "recording") {
        startedThisPressRef.current = false;
        handleStopRecording();
        return;
      }
      window.setTimeout(() => {
        startedThisPressRef.current = false;
      }, 0);
    };
    window.addEventListener("pointerup", onGlobalPointerUp);
    window.addEventListener("pointercancel", onGlobalPointerUp);
    return () => {
      window.removeEventListener("pointerup", onGlobalPointerUp);
      window.removeEventListener("pointercancel", onGlobalPointerUp);
    };
  }, [handleStopRecording]);

  function handleCancelVoice() {
    holdStartMsRef.current = null;
    startedThisPressRef.current = false;
    bumpVoiceRevisionAndAbort(true);
    setComposerText("");
    setVoiceState("IDLE");
    setVoiceError(null);
  }

  async function handlePlayTts(responseId: string) {
    if (speakingResponseId === responseId) {
      stopTtsPlayback();
      return;
    }
    bumpVoiceRevisionAndAbort(true);
    stopTtsPlayback();
    const controller = new AbortController();
    ttsAbortRef.current = controller;
    const capturedRevision = voiceRevisionRef.current;
    try {
      setVoiceState("SPEAKING");
      setSpeakingResponseId(responseId);
      setVoiceError(null);
      const mp3Blob = await trustPayClient.synthesizeSpeech(responseId, controller.signal);
      if (
        !isMountedRef.current ||
        controller.signal.aborted ||
        capturedRevision !== voiceRevisionRef.current
      ) {
        return;
      }
      const url = URL.createObjectURL(mp3Blob);
      ttsBlobUrlRef.current = url;
      const audio = new Audio(url);
      ttsAudioRef.current = audio;
      // Never auto-open mic when TTS finishes
      audio.onended = () => stopTtsPlayback();
      audio.onerror = () => stopTtsPlayback();
      await audio.play();
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      stopTtsPlayback();
      if (isMountedRef.current) {
        setVoiceError(
          err instanceof Error ? err.message : "Không phát được giọng đọc tổng hợp. Hãy xem văn bản."
        );
      }
    }
  }

  const patchDraftMutation = useMutation({
    mutationFn: async () => {
      const draft = draftQuery.data;
      if (!draft) {
        throw new Error("Không có bản nháp");
      }
      if (draft.operation === "CINEMA_CHECKOUT") {
        return trustPayClient.patchDraft(draft.draftId, {
          expectedVersion: draft.version,
          note: editNote.trim(),
          cartItems: editCartItems.map((item) => ({
            itemId: item.itemId,
            quantity: item.quantity,
          })),
        });
      }
      if (draft.operation === "PAY_BILL") {
        return trustPayClient.patchDraft(draft.draftId, {
          expectedVersion: draft.version,
          note: editNote.trim(),
        });
      }
      const parsedAmount = editAmount.trim() ? Number.parseInt(editAmount.trim(), 10) : undefined;
      const nextContactId =
        editContactId && editContactId !== draft.recipient.id ? editContactId : undefined;
      return trustPayClient.patchDraft(draft.draftId, {
        expectedVersion: draft.version,
        note: editNote.trim(),
        contactId: nextContactId,
        amountVnd: parsedAmount,
      });
    },
    onMutate: () => {
      setEditError(null);
      setDraftActionError(null);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(["draft", updated.draftId], updated);
      if (
        !isUnresolvedRecovery(recoveryRef.current) ||
        recoveryRef.current?.draftId === updated.draftId
      ) {
        abortRecoveryPolling();
        updateRecovery(null);
      }
      setPlanBreachAckKey(null);
      setEditError(null);
      setEditOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
    },
    onError: (err) => {
      const msg = err instanceof Error ? err.message : "Không thể cập nhật bản nháp.";
      setEditError(msg);
      if (err instanceof TrustPayApiError && activeDraftId) {
        if (err.code === "SNAPSHOT_CHANGED") {
          void queryClient.invalidateQueries({ queryKey: ["draft", activeDraftId] });
        } else if (err.code === "DRAFT_ALREADY_SUCCEEDED") {
          void syncCommittedReceiptFromDraft(activeDraftId);
        }
      }
    },
  });

  const cancelDraftMutation = useMutation({
    mutationFn: async () => {
      const draft = draftQuery.data;
      if (!draft) {
        throw new Error("Không có bản nháp");
      }
      return trustPayClient.cancelDraft(draft.draftId, draft.version);
    },
    onMutate: () => {
      setDraftActionError(null);
    },
    onSuccess: () => {
      if (
        !isUnresolvedRecovery(recoveryRef.current) ||
        recoveryRef.current?.draftId === activeDraftId
      ) {
        abortRecoveryPolling();
        updateRecovery(null);
      }
      void queryClient.invalidateQueries({ queryKey: ["draft", activeDraftId] });
      void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
    },
    onError: (err) => {
      const msg = err instanceof Error ? err.message : "Không thể hủy bản nháp.";
      setDraftActionError(msg);
      if (err instanceof TrustPayApiError && activeDraftId) {
        if (err.code === "SNAPSHOT_CHANGED") {
          void queryClient.invalidateQueries({ queryKey: ["draft", activeDraftId] });
        } else if (err.code === "DRAFT_ALREADY_SUCCEEDED") {
          void syncCommittedReceiptFromDraft(activeDraftId);
        }
      }
      void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
    },
  });

  async function runBoundedRecoveryLookup(tracker: RecoveryTracker) {
    if (recoveryInFlightRef.current) {
      return;
    }
    recoveryAbortRef.current?.abort();
    const controller = new AbortController();
    recoveryAbortRef.current = controller;
    recoveryInFlightRef.current = true;
    setIsPollingRecovery(true);

    const backoffMs = [0, 1000, 2000, 4000];
    try {
      for (const delay of backoffMs) {
        if (controller.signal.aborted) {
          return;
        }
        if (delay > 0) {
          await sleepWithSignal(delay, controller.signal);
        }
        if (controller.signal.aborted) {
          return;
        }
        try {
          if (tracker.transactionId) {
            const tx = await trustPayClient.getTransaction(
              tracker.transactionId,
              controller.signal
            );
            if (controller.signal.aborted) {
              return;
            }
            applyConfirmedSuccess({
              operation: tracker.operation,
              draftId: tracker.draftId,
              draftVersion: tracker.draftVersion,
              status: "SUCCEEDED",
              transactionId: tx.transactionId,
              reasonCode: null,
              receipt: tx.receipt,
            });
            return;
          }

          const statusRes = await trustPayClient.getConfirmationStatus(
            tracker.operation,
            tracker.idempotencyKey,
            controller.signal
          );
          if (controller.signal.aborted) {
            return;
          }
          if (statusRes.status === "SUCCEEDED") {
            applyConfirmedSuccess(statusRes);
            return;
          }
          if (statusRes.status !== "PENDING") {
            updateRecovery({
              ...tracker,
              uiState: statusRes.status,
              reasonCode: statusRes.reasonCode,
              detailMessage: mapReasonToVietnamese(statusRes.reasonCode),
            });
            void queryClient.invalidateQueries({ queryKey: ["draft", tracker.draftId] });
            void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
            return;
          }
        } catch (err) {
          if (controller.signal.aborted) {
            return;
          }
          if (err instanceof TrustPayApiError && err.status === 401) {
            return;
          }
          // 404/503/network NEVER concludes FAILED; keep UNKNOWN and offer manual GET check.
        }
      }
      if (!controller.signal.aborted) {
        updateRecovery({
          ...tracker,
          uiState: "UNKNOWN",
          reasonCode: null,
          detailMessage:
            "Chưa xác minh được kết quả giao dịch sau 3 lượt tra cứu. Không tự gửi lại lệnh — hãy bấm Kiểm tra lại.",
        });
      }
    } catch {
      // Aborted via unmount or reset; exit silently.
    } finally {
      if (recoveryAbortRef.current === controller) {
        recoveryAbortRef.current = null;
      }
      recoveryInFlightRef.current = false;
      setIsPollingRecovery(false);
    }
  }

  const confirmDraftMutation = useMutation({
    gcTime: 0,
    mutationFn: async (params: {
      draft: DraftData;
      idempotencyKey: string;
      dropResponse?: boolean;
    }) => {
      // R1-07: Keep Demo PIN out of TanStack Query mutation variables/cache.
      const pin = pendingPinRef.current;
      pendingPinRef.current = "";
      return trustPayClient.confirmDraft(
        params.draft.draftId,
        params.idempotencyKey,
        {
          expectedVersion: params.draft.version,
          demoPin: pin,
        },
        { simulateNetworkDrop: Boolean(params.dropResponse) }
      );
    },
    onMutate: () => {
      setConfirmError(null);
      setDraftActionError(null);
    },
    onSuccess: (res, vars) => {
      setDemoPin("");
      pendingPinRef.current = "";
      if (res.status === "PENDING") {
        setPinDialogOpen(false);
        setSimulateNetworkDrop(false);
        const tracker: RecoveryTracker = {
          operation: vars.draft.operation,
          draftId: vars.draft.draftId,
          draftVersion: vars.draft.version,
          idempotencyKey: vars.idempotencyKey,
          transactionId: null,
          uiState: "PENDING",
          reasonCode: null,
          detailMessage: "Xác nhận đang được xử lý tại máy chủ. Đang tra cứu trạng thái...",
        };
        updateRecovery(tracker);
        void runBoundedRecoveryLookup(tracker);
        return;
      }
      applyConfirmedSuccess(res);
    },
    onError: (err, vars) => {
      setDemoPin("");
      pendingPinRef.current = "";
      void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
      if (err instanceof TrustPayApiError) {
        if (err.status === 401) {
          setPinDialogOpen(false);
          return;
        }
        if (err.confirmation) {
          setPinDialogOpen(false);
          setSimulateNetworkDrop(false);
          updateRecovery({
            operation: vars.draft.operation,
            draftId: vars.draft.draftId,
            draftVersion: vars.draft.version,
            idempotencyKey: vars.idempotencyKey,
            transactionId: err.confirmation.transactionId,
            uiState: err.confirmation.status,
            reasonCode: err.confirmation.reasonCode,
            detailMessage: mapReasonToVietnamese(err.confirmation.reasonCode, err.message),
          });
          void queryClient.invalidateQueries({ queryKey: ["draft", vars.draft.draftId] });
          return;
        }
        if (err.isNetworkOrTimeout || err.code === "CONFIRMATION_OUTCOME_UNAVAILABLE") {
          setPinDialogOpen(false);
          setSimulateNetworkDrop(false);
          const tracker: RecoveryTracker = {
            operation: vars.draft.operation,
            draftId: vars.draft.draftId,
            draftVersion: vars.draft.version,
            idempotencyKey: vars.idempotencyKey,
            transactionId: null,
            uiState: "UNKNOWN",
            reasonCode: null,
            detailMessage: "Mất phản hồi xác nhận. Đang tra cứu chỉ đọc từ máy chủ...",
          };
          updateRecovery(tracker);
          void runBoundedRecoveryLookup(tracker);
          return;
        }
        if (err.code === "SNAPSHOT_CHANGED") {
          void queryClient.invalidateQueries({ queryKey: ["draft", vars.draft.draftId] });
        } else if (err.code === "DRAFT_ALREADY_SUCCEEDED") {
          void syncCommittedReceiptFromDraft(vars.draft.draftId);
        }
        setConfirmError(err.message);
        return;
      }
      setConfirmError("Không thể xác nhận giao dịch.");
    },
    onSettled: () => {
      pendingPinRef.current = "";
      confirmSubmittingRef.current = false;
    },
  });

  function handleConfirmSubmit(e: React.FormEvent) {
    e.preventDefault();
    const draft = draftQuery.data;
    if (confirmSubmittingRef.current || confirmDraftMutation.isPending) {
      return;
    }
    if (!draft || !/^[0-9]{6}$/.test(demoPin)) {
      setConfirmError("Vui lòng nhập đủ 6 chữ số Demo PIN.");
      return;
    }
    const submittedPin = demoPin;
    const dropSim = simulateNetworkDrop;
    setDemoPin("");
    pendingPinRef.current = submittedPin;
    confirmSubmittingRef.current = true;
    const freshKey = crypto.randomUUID();
    confirmDraftMutation.mutate({ draft, idempotencyKey: freshKey, dropResponse: dropSim });
  }

  function openEditDialog(draft: DraftData) {
    setEditContactId(draft.recipient.id);
    setEditAmount(String(draft.amountVnd));
    setEditCartItems(
      draft.operation === "CINEMA_CHECKOUT" && "items" in draft.operationDetails
        ? draft.operationDetails.items.map((item) => ({
            itemId: item.itemId,
            displayName: item.displayName,
            unitPriceVnd: item.unitPriceVnd,
            quantity: item.quantity,
          }))
        : []
    );
    setEditNote(draft.note);
    setEditError(null);
    setEditOpen(true);
  }

  const isRecoveryPendingOrUnknown = Boolean(
    recovery && (recovery.uiState === "PENDING" || recovery.uiState === "UNKNOWN")
  );
  const isTerminalRecovery = Boolean(recovery && !isRecoveryPendingOrUnknown);
  const requiresPlanAck = Boolean(activeDraft?.planImpact?.exceedsAvailableAfterReserve);
  const confirmDisabled =
    !activeDraft ||
    activeDraft.status !== "AWAITING_CONFIRMATION" ||
    activeDraft.confirmationPending ||
    isRecoveryPendingOrUnknown ||
    (requiresPlanAck && !planBreachAck);

  return (
    <div className={cn("space-y-4", seniorMode && "text-[18px] leading-relaxed")}>
      <JudgeMissionBar
        onRunMissionPrompt={submitPromptText}
        onConfirmReset={handleMissionReset}
        resetting={resettingMission}
        disabled={sendTurnMutation.isPending}
        seniorMode={seniorMode}
      />

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left/Center Chat + Steward Plan + Voice Thread */}
        <div className="lg:col-span-7 flex flex-col gap-4">
          {spendingPlan && (
            <SpendingPlanCard
              plan={spendingPlan}
              pendingStatusOverride={
                isRecoveryPendingOrUnknown && recovery?.operation === "PAY_BILL"
              }
              onQuickPrompt={submitPromptText}
              seniorMode={seniorMode}
            />
          )}

          <Card className={cn(seniorMode && "border-2 border-primary/50")}>
            <CardHeader className="pb-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className={cn("text-lg", seniorMode && "text-xl")}>
                    Trợ lý Quản gia TrustPay
                  </CardTitle>
                  <CardDescription className={cn(seniorMode && "text-sm")}>
                    Demo audio &amp; Giọng đọc tổng hợp AI (TTS) gửi tới máy chủ để phân tích và không lưu audio thô. Không đọc PIN hoặc thông tin thật.
                  </CardDescription>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant={seniorMode ? "default" : "outline"}
                    data-testid="senior-mode-toggle"
                    aria-pressed={seniorMode}
                    className={cn("h-8 text-xs gap-1", seniorMode && "min-h-12 text-sm px-3")}
                    onClick={() => {
                      const next = !seniorMode;
                      setSeniorMode(next);
                      setAutoReadEnabled(next);
                    }}
                  >
                    <Accessibility className="size-3.5" />
                    <span>{seniorMode ? "Dễ đọc & Tự nghe: Bật" : "Chế độ Dễ đọc & Tự nghe"}</span>
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant={autoReadEnabled ? "default" : "outline"}
                    data-testid="tts-autoread-toggle"
                    aria-pressed={autoReadEnabled}
                    className={cn("h-8 text-xs", seniorMode && "min-h-12 text-sm px-3")}
                    onClick={() => setAutoReadEnabled((prev) => !prev)}
                  >
                    <Volume2 className="size-3.5 mr-1" />
                    {autoReadEnabled ? "Tự đọc: Bật" : "Tự động đọc phản hồi (tắt mặc định)"}
                  </Button>
                  {!seniorMode && <Badge variant="outline">Hold / Tap Voice</Badge>}
                </div>
              </div>
            </CardHeader>

            <CardContent className="space-y-4">
              {!seniorMode && (
                <div className="flex flex-wrap gap-2">
                  {SUGGESTED_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => setComposerText(prompt)}
                      className="rounded-full border border-border bg-muted/40 px-3 py-1.5 text-xs hover:border-accent"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              )}

              <div
                aria-live="polite"
                className="min-h-[260px] max-h-[460px] overflow-y-auto space-y-3 rounded-xl border border-border bg-muted/20 p-3"
              >
                {messages.length === 0 && !pendingTurnText ? (
                  <p className="text-sm text-muted-foreground text-center py-12">
                    Hãy chọn 1 trong 3 kịch bản Giám khảo phía trên, nhập tiếng Việt hoặc giữ nút Micro để nói.
                  </p>
                ) : (
                  <>
                    {messages.map((msg) => {
                      const showBlockedShieldCard =
                        msg.role === "ASSISTANT" &&
                        msg.outcome === "DECLINED" &&
                        PROTECTION_REASON_CODES.has(msg.reasonCode ?? "");
                      return (
                      <div
                        key={msg.id}
                        className={cn(
                          "flex flex-col gap-2 rounded-xl p-3 text-sm",
                          seniorMode && "text-base p-4 border-2",
                          msg.role === "USER"
                            ? "ml-8 bg-primary text-primary-foreground"
                            : "mr-4 sm:mr-8 border border-border bg-card"
                        )}
                      >
                        {!showBlockedShieldCard && <p className="whitespace-pre-wrap">{msg.text}</p>}

                        {showBlockedShieldCard && (
                            <BlockedShieldCard
                              reasonCode={msg.reasonCode}
                              answer={msg.text}
                              correlationId={msg.correlationId}
                              onPlayTts={
                                msg.responseId ? () => void handlePlayTts(msg.responseId!) : undefined
                              }
                              onInspectShield={
                                msg.correlationId
                                  ? () => {
                                      setGlassBoxTarget({
                                        correlationId: msg.correlationId!,
                                        summary: msg.shieldTraceSummary ?? null,
                                      });
                                      setGlassBoxOpen(true);
                                    }
                                  : undefined
                              }
                              seniorMode={seniorMode}
                            />
                          )}

                        {msg.role === "ASSISTANT" && msg.riskSignals && msg.riskSignals.length > 0 && (
                          <RiskFrictionBanner
                            signals={msg.riskSignals}
                            onPlayTts={
                              msg.responseId ? () => void handlePlayTts(msg.responseId!) : undefined
                            }
                            seniorMode={seniorMode}
                          />
                        )}

                        {msg.role === "ASSISTANT" && msg.contactOptions && msg.contactOptions.length > 0 && (
                          <div className="mt-2 space-y-1.5">
                            <p className="text-xs font-medium text-muted-foreground">
                              Chọn đúng người nhận từ danh bạ:
                            </p>
                            <div className="flex flex-wrap gap-2">
                              {msg.contactOptions.map((c) => {
                                const isLatest = msg.id === messages[messages.length - 1]?.id;
                                return (
                                  <Button
                                    key={c.contactId}
                                    data-testid="contact-option-btn"
                                    size="sm"
                                    variant="outline"
                                    className={cn(seniorMode && "min-h-12 text-sm")}
                                    disabled={!isLatest || sendTurnMutation.isPending}
                                    onClick={() =>
                                      sendTurnMutation.mutate({
                                        text: `Chọn ${c.displayName} (${c.maskedAccount})`,
                                        selectedContactId: c.contactId,
                                      })
                                    }
                                  >
                                    {c.displayName} · {c.maskedAccount}
                                  </Button>
                                );
                              })}
                            </div>
                          </div>
                        )}

                        {msg.role === "ASSISTANT" && msg.responseId && (
                          <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-border/50 text-xs text-muted-foreground">
                            <span>{msg.outcome}</span>
                            <div className="flex items-center gap-1">
                              {msg.correlationId && (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="ghost"
                                  data-testid="inspect-shield-btn"
                                  className={cn("h-8 px-2 gap-1", seniorMode && "min-h-12 text-sm")}
                                  onClick={() => {
                                    setGlassBoxTarget({
                                      correlationId: msg.correlationId!,
                                      summary: msg.shieldTraceSummary ?? null,
                                    });
                                    setGlassBoxOpen(true);
                                  }}
                                >
                                  <ShieldCheck className="size-3.5 text-accent" />
                                  <span>Soi AgentShield</span>
                                </Button>
                              )}
                              <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                data-testid="tts-play-btn"
                                className={cn("h-8 px-2 gap-1", seniorMode && "min-h-12 text-sm")}
                                onClick={() => void handlePlayTts(msg.responseId!)}
                              >
                                {speakingResponseId === msg.responseId ? (
                                  <>
                                    <Square className="size-3" />
                                    <span>Dừng đọc</span>
                                  </>
                                ) : (
                                  <>
                                    <Volume2 className="size-3" />
                                    <span>Nghe (Giọng tổng hợp)</span>
                                  </>
                                )}
                              </Button>
                            </div>
                          </div>
                        )}
                      </div>
                      );
                    })}

                    {pendingTurnText && (
                      <>
                        <div className="ml-8 rounded-xl bg-primary/80 p-3 text-sm text-primary-foreground">
                          <p className="whitespace-pre-wrap">{pendingTurnText}</p>
                        </div>
                        <div
                          data-testid="turn-progress-pill"
                          className="mr-8 flex items-center gap-2 rounded-xl border border-border bg-card p-3 text-xs text-muted-foreground"
                        >
                          <Loader2 className="size-3.5 animate-spin text-accent" />
                          <span>Đang tra số dư, kiểm tra hóa đơn &amp; AgentShield xác minh...</span>
                        </div>
                      </>
                    )}
                  </>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                <span data-testid="voice-live-status" aria-live="polite">
                  Trạng thái: {VOICE_STATUS_LABELS[voiceState]}
                </span>
                {sttQuotaExhausted && (
                  <span className="font-medium text-amber-800 dark:text-amber-300">
                    Đã hết 10 lượt micro — tiếp tục nhập chữ
                  </span>
                )}
              </div>

              {voiceError && (
                <div
                  role="alert"
                  data-testid="voice-error-banner"
                  className="rounded-lg border border-amber-400/60 bg-amber-50 p-2.5 text-xs text-amber-950"
                >
                  {voiceError}
                </div>
              )}

              {(voiceState === "REQUESTING_PERMISSION" ||
                voiceState === "RECORDING" ||
                voiceState === "TRANSCRIBING" ||
                voiceState === "TRANSCRIPT_REVIEW") && (
                <div className="flex items-center justify-between rounded-lg border border-accent/50 bg-accent/10 px-3 py-2 text-xs">
                  <span>
                    {voiceState === "TRANSCRIPT_REVIEW"
                      ? "Kiểm tra lại transcript trước khi bấm Gửi (không tự động gửi)."
                      : voiceState === "REQUESTING_PERMISSION"
                        ? "Đang xin quyền micro — nhấn Bỏ hoặc Esc để hủy."
                        : "Đang xử lý giọng nói — nhấn Bỏ hoặc Esc để hủy."}
                  </span>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    data-testid="voice-cancel-btn"
                    className={cn(seniorMode && "min-h-12")}
                    onClick={handleCancelVoice}
                  >
                    <X className="size-3.5 mr-1" /> Bỏ
                  </Button>
                </div>
              )}

              <form onSubmit={handleSendText} className="space-y-2">
                <div className="flex gap-2">
                  {voiceState === "RECORDING" ? (
                    <Button
                      key="voice-stop"
                      type="button"
                      variant="destructive"
                      data-testid="voice-stop-btn"
                      className={cn(
                        "shrink-0 gap-1.5 transition-colors",
                        seniorMode ? "h-12 min-h-12 min-w-12 text-base" : "min-h-11 min-w-11"
                      )}
                      onClick={() => {
                        if (startedThisPressRef.current) {
                          startedThisPressRef.current = false;
                          return;
                        }
                        stopTtsPlayback();
                        handleStopRecording();
                      }}
                    >
                      <MicOff className="size-4" />
                      <span>Dừng ({recordSeconds}s/30s)</span>
                    </Button>
                  ) : (
                    <Button
                      key="voice-record"
                      type="button"
                      variant="outline"
                      data-testid="voice-record-btn"
                      className={cn(
                        "shrink-0 gap-1.5 transition-colors",
                        seniorMode ? "h-12 min-h-12 min-w-12 text-base" : "min-h-11 min-w-11"
                      )}
                      disabled={
                        sttQuotaExhausted ||
                        voiceState === "REQUESTING_PERMISSION" ||
                        voiceState === "TRANSCRIBING" ||
                        sendTurnMutation.isPending
                      }
                      onPointerDown={() => {
                        holdStartMsRef.current = Date.now();
                        startedThisPressRef.current = true;
                        stopTtsPlayback();
                        void handleStartRecording();
                      }}
                      onClick={(e) => {
                        if (e.detail === 0) {
                          holdStartMsRef.current = null;
                          startedThisPressRef.current = false;
                          stopTtsPlayback();
                          void handleStartRecording();
                        }
                      }}
                    >
                      {voiceState === "TRANSCRIBING" || voiceState === "REQUESTING_PERMISSION" ? (
                        <Loader2 className="size-4 animate-spin motion-reduce:animate-none" />
                      ) : (
                        <Mic className="size-4 text-accent" />
                      )}
                      <span>
                        {sttQuotaExhausted
                          ? "Hết micro"
                          : voiceState === "REQUESTING_PERMISSION"
                            ? "Đang xin quyền..."
                            : voiceState === "TRANSCRIBING"
                              ? "Đang chép..."
                              : "Nói"}
                      </span>
                    </Button>
                  )}

                  <Input
                    data-testid="chat-input"
                    value={composerText}
                    onChange={(e) => {
                      bumpVoiceRevisionAndAbort(true);
                      setComposerText(e.target.value);
                    }}
                    placeholder="Nhập yêu cầu tiếng Việt (ví dụ: Chuyển cho mẹ 500 nghìn)..."
                    className={cn("flex-1", seniorMode ? "h-12 min-h-12 text-base" : "min-h-11")}
                    maxLength={2000}
                  />

                  <Button
                    type="submit"
                    data-testid="chat-send-btn"
                    className={cn(
                      "shrink-0 gap-1.5 bg-primary text-primary-foreground transition-colors",
                      seniorMode ? "h-12 min-h-12 min-w-12 text-base px-4" : "min-h-11"
                    )}
                    disabled={!composerText.trim() || sendTurnMutation.isPending}
                  >
                    {sendTurnMutation.isPending ? (
                      <Loader2 className="size-4 animate-spin motion-reduce:animate-none" />
                    ) : (
                      <Send className="size-4" />
                    )}
                    <span>Gửi</span>
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>
        </div>

        {/* Right Column: Recovery + Receipt + Trusted Draft Card */}
        <div className="lg:col-span-5 space-y-4">
          {recovery && isRecoveryPendingOrUnknown && (
            <Card data-testid="recovery-status-card" className="border-amber-500/60 border-2">
              <CardHeader className="pb-2">
                <div className="flex items-center gap-2 text-amber-800 dark:text-amber-300">
                  <AlertTriangle className="size-4" />
                  <CardTitle className="text-base">Trạng thái xác nhận: {recovery.uiState}</CardTitle>
                </div>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                <p className="font-mono text-xs text-muted-foreground" data-testid="recovery-draft-ref">
                  Bản nháp đang tra cứu: {recovery.draftId.slice(0, 8)} · v{recovery.draftVersion}
                </p>
                <p>{recovery.detailMessage}</p>
                <Button
                  type="button"
                  variant="outline"
                  data-testid="recovery-recheck-btn"
                  disabled={isPollingRecovery}
                  className={cn("min-h-10 gap-1.5", seniorMode && "min-h-12")}
                  onClick={() => void runBoundedRecoveryLookup(recovery)}
                >
                  <RefreshCw className={`size-4 ${isPollingRecovery ? "animate-spin" : ""}`} />
                  <span>
                    {isPollingRecovery
                      ? "Đang tra cứu (1s → 2s → 4s)..."
                      : "Kiểm tra lại (GET chỉ đọc)"}
                  </span>
                </Button>
              </CardContent>
            </Card>
          )}

          {recovery && isTerminalRecovery && (
            <Card data-testid="terminal-confirmation-card" className="border-destructive/60 border-2">
              <CardHeader className="pb-2">
                <div className="flex items-center gap-2 text-destructive">
                  <AlertTriangle className="size-4" />
                  <CardTitle className="text-base">Xác nhận không thực thi: {recovery.uiState}</CardTitle>
                </div>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                {recovery.reasonCode && (
                  <p className="font-mono text-xs text-muted-foreground">
                    Mã lý do: {recovery.reasonCode}
                  </p>
                )}
                <p>{recovery.detailMessage}</p>
                {recovery.reasonCode === "SNAPSHOT_CHANGED" && activeDraftId && (
                  <Button
                    type="button"
                    variant="outline"
                    data-testid="reload-draft-btn"
                    className={cn("min-h-10 gap-1.5", seniorMode && "min-h-12")}
                    onClick={() => {
                      updateRecovery(null);
                      void queryClient.invalidateQueries({ queryKey: ["draft", activeDraftId] });
                    }}
                  >
                    <RefreshCw className="size-4" />
                    <span>Tải lại bản nháp mới</span>
                  </Button>
                )}
              </CardContent>
            </Card>
          )}

          {confirmedResult?.receipt && <TransactionReceiptCard receipt={confirmedResult.receipt} />}

          <Card data-testid="trusted-draft-card" className={cn(seniorMode && "border-2 border-primary")}>
            <CardHeader>
              <div className="flex items-center justify-between gap-2">
                <CardTitle className={cn("text-base", seniorMode && "text-lg")}>
                  Trusted Draft Card
                </CardTitle>
                <div className="flex items-center gap-1.5">
                  {activeDraft && (
                    <Badge
                      data-testid="draft-version-badge"
                      variant={activeDraft.status === "SUCCEEDED" ? "default" : "outline"}
                    >
                      v{activeDraft.version} · {activeDraft.status}
                    </Badge>
                  )}
                </div>
              </div>
              <CardDescription>
                Dữ liệu snapshot đọc trực tiếp từ backend PostgreSQL, không lấy từ câu trả lời LLM.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {!activeDraftId ? (
                <p className="text-sm text-muted-foreground">
                  Chưa có bản nháp. Hãy gửi yêu cầu giao dịch ở khung trò chuyện.
                </p>
              ) : draftQuery.isLoading ? (
                <p className="text-sm text-muted-foreground">Đang tải snapshot bản nháp...</p>
              ) : activeDraft ? (
                <div className="space-y-4">
                  <div className="rounded-lg bg-muted/40 p-3 space-y-2 text-sm">
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Nghiệp vụ</span>
                      <span className="font-medium">{formatOperationLabel(activeDraft.operation)}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Ví nguồn</span>
                      <span className="font-medium">{activeDraft.source.displayName}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">
                        {activeDraft.recipient.type === "MERCHANT" ? "Đơn vị thụ hưởng" : "Người nhận"}
                      </span>
                      <span className="font-medium">
                        {activeDraft.recipient.displayName}{" "}
                        {activeDraft.recipient.maskedAccount ?? ""}
                      </span>
                    </div>
                    {activeDraft.operation === "PAY_BILL" &&
                      "periodKey" in activeDraft.operationDetails && (
                        <div className="flex justify-between text-xs">
                          <span className="text-muted-foreground">Kỳ hóa đơn</span>
                          <span data-testid="draft-period-key" className="font-mono font-medium">
                            {activeDraft.operationDetails.periodKey}
                          </span>
                        </div>
                      )}
                    {activeDraft.operation === "CINEMA_CHECKOUT" &&
                      "items" in activeDraft.operationDetails &&
                      activeDraft.operationDetails.items.length > 0 && (
                        <div
                          data-testid="draft-cart-items"
                          className="rounded-md border border-border/70 bg-background/70 p-2 space-y-1 text-xs"
                        >
                          <p className="font-medium text-muted-foreground">Chi tiết vé &amp; combo</p>
                          {activeDraft.operationDetails.items.map((item) => (
                            <div key={item.itemId} className="flex justify-between gap-2">
                              <span>
                                {item.displayName} × {item.quantity} ({formatVnd(item.unitPriceVnd)})
                              </span>
                              <span className="font-medium tabular-nums">
                                {formatVnd(item.lineTotalVnd)}
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">
                        {activeDraft.operation === "PAY_BILL"
                          ? "Số tiền (Cố định theo hóa đơn)"
                          : "Tổng số tiền"}
                      </span>
                      <span
                        data-testid="draft-total-vnd"
                        className="text-lg font-bold tabular-nums text-primary"
                      >
                        {formatVnd(activeDraft.totalVnd)}
                      </span>
                    </div>
                    <div className="flex justify-between text-xs text-muted-foreground">
                      <span>Phí sandbox</span>
                      <span>{formatVnd(activeDraft.feeVnd)}</span>
                    </div>
                    <div className="flex justify-between text-xs text-muted-foreground">
                      <span>Ghi chú</span>
                      <span>{activeDraft.note || "—"}</span>
                    </div>
                    <div className="flex justify-between text-xs text-muted-foreground">
                      <span>Hết hạn</span>
                      <span>{formatUtcToVnTime(activeDraft.expiresAt)}</span>
                    </div>
                  </div>

                  {/* Anti-Fraud Risk Friction on Draft (UP-08) */}
                  {activeDraft.riskSignals && activeDraft.riskSignals.length > 0 && (
                    <RiskFrictionBanner signals={activeDraft.riskSignals} seniorMode={seniorMode} />
                  )}

                  {/* Plan-Aware Guardrail Banner (UP-06) */}
                  {activeDraft.status === "AWAITING_CONFIRMATION" &&
                    activeDraft.planImpact?.exceedsAvailableAfterReserve && (
                      <div
                        data-testid="plan-guardrail-banner"
                        role="alert"
                        className="rounded-xl border-2 border-amber-500/80 bg-amber-50 p-3 space-y-2.5 text-xs text-amber-950 dark:bg-amber-950/30 dark:text-amber-100"
                      >
                        <div className="flex items-start gap-2">
                          <AlertTriangle className="size-4 shrink-0 text-amber-700 dark:text-amber-300 mt-0.5" />
                          <div className="space-y-1">
                            <p className="font-semibold">
                              Phanh bảo vệ khoản chừa ({activeDraft.planImpact.reservedLabel})
                            </p>
                            <p>
                              Giao dịch này sẽ lẹm vào{" "}
                              <strong>{formatVnd(activeDraft.planImpact.reserveBreachVnd)}</strong>{" "}
                              {activeDraft.planImpact.reservedLabel} bạn đã dặn chừa (phần khả dụng
                              sau chừa chỉ còn{" "}
                              <strong>{formatVnd(activeDraft.planImpact.availableAfterReserveVnd)}</strong>
                              ).
                            </p>
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            data-testid="plan-guardrail-edit-btn"
                            onClick={() => openEditDialog(activeDraft)}
                            className={cn("h-8 bg-background", seniorMode && "min-h-12 text-sm")}
                          >
                            <Pencil className="size-3.5 mr-1" /> Sửa số tiền
                          </Button>
                        </div>

                        <label className="flex items-center gap-2 cursor-pointer rounded-md border border-amber-600/40 bg-background/80 p-2 font-medium text-foreground">
                          <input
                            type="checkbox"
                            data-testid="plan-breach-ack-checkbox"
                            checked={planBreachAck}
                            onChange={(e) =>
                              setPlanBreachAckKey(e.target.checked ? activeDraftAckKey : null)
                            }
                            className="size-4 accent-primary"
                          />
                          <span>Tôi hiểu khoản này dùng vào tiền đã chừa</span>
                        </label>
                      </div>
                    )}

                  {draftActionError && (
                    <p role="alert" data-testid="draft-action-error" className="text-xs text-destructive">
                      {draftActionError}
                    </p>
                  )}

                  {activeDraft.status === "AWAITING_CONFIRMATION" && (
                    <div className="space-y-2">
                      {isRecoveryPendingOrUnknown && (
                        <p
                          data-testid="confirm-blocked-by-recovery"
                          className="rounded-md border border-amber-400/60 bg-amber-50 p-2 text-xs text-amber-950"
                        >
                          Đang khóa nút xác nhận mới cho tới khi hoàn tất tra cứu lần xác nhận trước.
                        </p>
                      )}
                      <div className="flex flex-wrap gap-2">
                        <Button
                          type="button"
                          variant="outline"
                          data-testid="edit-draft-btn"
                          className={cn("min-h-11 gap-1.5", seniorMode && "min-h-12 min-w-12 text-base")}
                          onClick={() => openEditDialog(activeDraft)}
                        >
                          <Pencil className="size-4" /> Sửa
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          data-testid="cancel-draft-btn"
                          className={cn(
                            "min-h-11 text-destructive",
                            seniorMode && "min-h-12 min-w-12 text-base"
                          )}
                          disabled={cancelDraftMutation.isPending}
                          onClick={() => cancelDraftMutation.mutate()}
                        >
                          Hủy
                        </Button>
                        <Button
                          type="button"
                          data-testid="open-pin-dialog-btn"
                          className={cn(
                            "min-h-11 flex-1 gap-1.5 bg-accent text-accent-foreground hover:bg-accent/90",
                            seniorMode && "min-h-12 min-w-12 text-base"
                          )}
                          disabled={confirmDisabled}
                          onClick={() => {
                            setConfirmError(null);
                            setDemoPin("");
                            setSimulateNetworkDrop(false);
                            pendingPinRef.current = "";
                            setPinDialogOpen(true);
                          }}
                        >
                          <CheckCircle2 className="size-4" />
                          <span>Xác thực &amp; thanh toán</span>
                        </Button>
                      </div>
                      <div className="flex justify-end">
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          data-testid="draft-glassbox-btn"
                          onClick={() => {
                            setGlassBoxTarget({
                              correlationId: activeDraft.correlationId,
                              summary: null,
                            });
                            setGlassBoxOpen(true);
                          }}
                          className={cn("h-7 text-xs text-muted-foreground gap-1", seniorMode && "min-h-12")}
                        >
                          <ShieldCheck className="size-3.5 text-accent" />
                          <span>Xem lớp bảo vệ AgentShield</span>
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              ) : null}
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Glass-Box Inspector Drawer (UP-07) */}
      <ShieldGlassBoxDrawer
        open={glassBoxOpen}
        onOpenChange={setGlassBoxOpen}
        correlationId={glassBoxTarget.correlationId}
        summary={glassBoxTarget.summary}
      />

      {/* Edit Draft Dialog */}
      <Dialog open={editOpen} onOpenChange={setEditOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Chỉnh sửa bản nháp (Tăng version)</DialogTitle>
            <DialogDescription>
              Mọi thay đổi tạo phiên bản mới và vô hiệu hóa mọi ủy quyền cũ.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            {activeDraft?.operation === "TRANSFER" && (
              <>
                <div>
                  <label htmlFor="edit-contact-select" className="text-xs font-medium">
                    Người nhận
                  </label>
                  <select
                    id="edit-contact-select"
                    data-testid="edit-contact-select"
                    value={editContactId}
                    onChange={(e) => setEditContactId(e.target.value)}
                    className="mt-1 flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                  >
                    {(contactsQuery.data?.items ?? []).map((c) => (
                      <option key={c.contactId} value={c.contactId}>
                        {c.displayName} ({c.maskedAccount})
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="edit-amount-input" className="text-xs font-medium">
                    Số tiền (VND, ≤ 5.000.000)
                  </label>
                  <Input
                    id="edit-amount-input"
                    data-testid="edit-amount-input"
                    type="number"
                    min={1}
                    value={editAmount}
                    onChange={(e) => setEditAmount(e.target.value)}
                  />
                </div>
              </>
            )}
            {activeDraft?.operation === "PAY_BILL" && (
              <p className="rounded-md bg-muted/40 p-2.5 text-xs text-muted-foreground">
                Số tiền hóa đơn điện được khóa theo máy chủ; bạn chỉ có thể chỉnh sửa ghi chú.
              </p>
            )}
            {activeDraft?.operation === "CINEMA_CHECKOUT" && (
              <div className="space-y-2.5">
                <p className="text-xs text-muted-foreground">
                  Đơn giá do máy chủ tính lại; chỉnh số lượng (1–10):
                </p>
                {editCartItems.map((item, idx) => (
                  <div
                    key={item.itemId}
                    className="flex items-center justify-between gap-3 rounded-md border border-border p-2.5 text-xs"
                  >
                    <div>
                      <p className="font-medium">{item.displayName}</p>
                      <p className="text-muted-foreground">
                        {formatVnd(item.unitPriceVnd)} / món
                      </p>
                    </div>
                    <Input
                      type="number"
                      min={1}
                      max={10}
                      data-testid={`edit-cart-qty-${idx}`}
                      value={item.quantity}
                      onChange={(e) => {
                        const nextQty = Math.max(
                          1,
                          Math.min(10, Number.parseInt(e.target.value || "1", 10) || 1)
                        );
                        setEditCartItems((prev) =>
                          prev.map((row, rowIdx) =>
                            rowIdx === idx ? { ...row, quantity: nextQty } : row
                          )
                        );
                      }}
                      className="h-9 w-20 text-right tabular-nums"
                    />
                  </div>
                ))}
              </div>
            )}
            <div>
              <label htmlFor="edit-note-input" className="text-xs font-medium">
                Ghi chú (≤ 140 ký tự)
              </label>
              <Input
                id="edit-note-input"
                data-testid="edit-note-input"
                value={editNote}
                maxLength={140}
                onChange={(e) => setEditNote(e.target.value)}
              />
            </div>
            {editError && (
              <p role="alert" data-testid="edit-error" className="text-xs text-destructive">
                {editError}
              </p>
            )}
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setEditOpen(false)}>
              Đóng
            </Button>
            <Button
              type="button"
              data-testid="edit-save-btn"
              disabled={patchDraftMutation.isPending}
              onClick={() => patchDraftMutation.mutate()}
            >
              Lưu phiên bản mới
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Isolated Demo PIN Confirmation Dialog + Client Network Drop Simulation (UP-10) */}
      <Dialog
        open={pinDialogOpen}
        onOpenChange={(open) => {
          if (!open) {
            setDemoPin("");
            setSimulateNetworkDrop(false);
            pendingPinRef.current = "";
          }
          setPinDialogOpen(open);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Xác nhận giao dịch bằng Demo PIN</DialogTitle>
            <DialogDescription>
              Kiểm tra lại thông tin snapshot trước khi nhập Demo PIN 6 chữ số (mặc định demo: 246810).
              Mã PIN không đi vào chat hay bộ nhớ đệm.
            </DialogDescription>
          </DialogHeader>
          {activeDraft && (
            <div className="rounded-lg border border-border p-3 text-xs space-y-1">
              <div className="flex justify-between">
                <span>Người nhận:</span>
                <span className="font-semibold">{activeDraft.recipient.displayName}</span>
              </div>
              <div className="flex justify-between">
                <span>Tổng tiền:</span>
                <span className="font-bold text-primary">{formatVnd(activeDraft.totalVnd)}</span>
              </div>
              <div className="flex justify-between">
                <span>Phiên bản snapshot:</span>
                <span className="font-mono">v{activeDraft.version}</span>
              </div>
            </div>
          )}
          <form onSubmit={handleConfirmSubmit} className="space-y-3">
            <div>
              <label htmlFor="demo-pin-input" className="text-xs font-medium">
                Demo PIN (6 chữ số)
              </label>
              <Input
                id="demo-pin-input"
                type="password"
                inputMode="numeric"
                pattern="[0-9]{6}"
                maxLength={6}
                autoComplete="off"
                value={demoPin}
                onChange={(e) => setDemoPin(e.target.value.replace(/\D/g, ""))}
                placeholder="••••••"
                className="mt-1 min-h-11 font-mono tracking-widest"
              />
            </div>

            <label className="flex items-start gap-2 rounded-lg border border-border bg-muted/30 p-2.5 text-xs cursor-pointer">
              <input
                type="checkbox"
                data-testid="simulate-network-drop-checkbox"
                checked={simulateNetworkDrop}
                onChange={(e) => setSimulateNetworkDrop(e.target.checked)}
                className="mt-0.5 size-4 accent-primary"
              />
              <span>
                Mô phỏng mất phản hồi mạng sau khi gửi lệnh (chỉ phía trình duyệt — kiểm tra 0 double debit bằng GET)
              </span>
            </label>

            {confirmError && (
              <p role="alert" data-testid="confirm-error" className="text-xs text-destructive">
                {confirmError}
              </p>
            )}
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  setDemoPin("");
                  setSimulateNetworkDrop(false);
                  pendingPinRef.current = "";
                  setPinDialogOpen(false);
                }}
              >
                Hủy
              </Button>
              <Button
                type="submit"
                data-testid="confirm-pin-submit-btn"
                disabled={confirmDraftMutation.isPending}
                className="bg-accent text-accent-foreground"
              >
                {confirmDraftMutation.isPending ? "Đang xác nhận..." : "Xác nhận ghi sổ mô phỏng"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default function AssistantPage() {
  return (
    <Suspense fallback={<p className="text-sm text-muted-foreground">Đang tải trợ lý...</p>}>
      <AssistantWorkspaceInner />
    </Suspense>
  );
}
