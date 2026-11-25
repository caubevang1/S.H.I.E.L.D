"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Mic,
  MicOff,
  Pencil,
  RefreshCw,
  Send,
  Square,
  Volume2,
  X,
} from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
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
import { TransactionReceiptCard } from "@/features/transactions/transaction-receipt-card";
import { trustPayClient } from "@/lib/api/client";
import { TrustPayApiError, mapReasonToVietnamese } from "@/lib/api/errors";
import type {
  ConfirmationResult,
  ContactOption,
  DraftData,
  UiConfirmationState,
} from "@/lib/api/types";
import { formatOperationLabel, formatUtcToVnTime, formatVnd } from "@/lib/format";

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
  outcome?: string;
  reasonCode?: string | null;
  contactOptions?: ContactOption[];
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
];

const VOICE_STATUS_LABELS: Record<VoiceUiState, string> = {
  IDLE: "Sẵn sàng nhập chữ hoặc nói",
  REQUESTING_PERMISSION: "Đang xin quyền micro...",
  RECORDING: "Đang ghi âm (nhấn Dừng hoặc Esc)",
  TRANSCRIBING: "Đang chuyển giọng nói thành chữ...",
  TRANSCRIPT_REVIEW: "Kiểm tra lại transcript trước khi Gửi",
  THINKING: "Trợ lý đang xử lý...",
  SPEAKING: "Đang phát giọng tổng hợp",
  ERROR: "Chế độ nhập chữ dự phòng đang sẵn sàng",
};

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
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);

  // Voice anti-race & cleanup refs (Doc 13 §13.2.3)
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

  // Draft edit, cancel & Demo PIN dialog states (PIN never enters chat/cache/localStorage)
  const [editOpen, setEditOpen] = useState(false);
  const [editContactId, setEditContactId] = useState("");
  const [editAmount, setEditAmount] = useState("");
  const [editCartItems, setEditCartItems] = useState<
    Array<{ itemId: string; displayName: string; unitPriceVnd: number; quantity: number }>
  >([]);
  const [editNote, setEditNote] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const [draftActionError, setDraftActionError] = useState<string | null>(null);
  const [pinDialogOpen, setPinDialogOpen] = useState(false);
  const [demoPin, setDemoPin] = useState("");
  const [confirmError, setConfirmError] = useState<string | null>(null);
  const [recovery, setRecovery] = useState<RecoveryTracker | null>(null);
  const [isPollingRecovery, setIsPollingRecovery] = useState(false);
  const [confirmedResult, setConfirmedResult] = useState<ConfirmationResult | null>(null);

  const recoveryAbortRef = useRef<AbortController | null>(null);
  const recoveryInFlightRef = useRef(false);
  const confirmSubmittingRef = useRef(false);

  const draftQuery = useQuery({
    queryKey: ["draft", activeDraftId],
    queryFn: () => trustPayClient.getDraft(activeDraftId!),
    enabled: Boolean(activeDraftId),
  });

  const contactsQuery = useQuery({
    queryKey: ["contacts"],
    queryFn: () => trustPayClient.getContacts(),
  });

  function abortRecoveryPolling() {
    recoveryAbortRef.current?.abort();
    recoveryAbortRef.current = null;
    recoveryInFlightRef.current = false;
    setIsPollingRecovery(false);
  }

  useEffect(() => {
    return () => {
      abortRecoveryPolling();
      sttAbortRef.current?.abort();
      ttsAbortRef.current?.abort();
      mediaStreamRef.current?.getTracks().forEach((t) => t.stop());
      if (ttsAudioRef.current) {
        ttsAudioRef.current.pause();
      }
      if (ttsBlobUrlRef.current) {
        URL.revokeObjectURL(ttsBlobUrlRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (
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
        if (mediaRecorderRef.current?.state === "recording") {
          mediaRecorderRef.current.stop();
        }
        mediaStreamRef.current?.getTracks().forEach((t) => t.stop());
        mediaStreamRef.current = null;
        setComposerText("");
        setVoiceState("IDLE");
        setVoiceError(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [voiceState]);

  useEffect(() => {
    if (voiceState !== "RECORDING") {
      return;
    }
    const timer = window.setInterval(() => {
      setRecordSeconds((prev) => {
        if (prev + 1 >= 30) {
          mediaRecorderRef.current?.stop();
          return 30;
        }
        return prev + 1;
      });
    }, 1000);
    return () => window.clearInterval(timer);
  }, [voiceState]);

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

  function bumpVoiceRevisionAndAbort() {
    voiceRevisionRef.current += 1;
    sttAbortRef.current?.abort();
    sttAbortRef.current = null;
  }

  async function ensureConversationId(): Promise<string> {
    if (conversationId) {
      return conversationId;
    }
    const created = await trustPayClient.createConversation();
    setConversationId(created.conversationId);
    return created.conversationId;
  }

  async function syncCommittedReceiptFromDraft(draftId: string) {
    try {
      const latest = await trustPayClient.getDraft(draftId);
      queryClient.setQueryData(["draft", draftId], latest);
      if (latest.status === "SUCCEEDED" && latest.transactionId) {
        const tx = await trustPayClient.getTransaction(latest.transactionId);
        setConfirmedResult({
          operation: latest.operation,
          draftId: latest.draftId,
          draftVersion: latest.version,
          status: "SUCCEEDED",
          transactionId: tx.transactionId,
          reasonCode: null,
          receipt: tx.receipt,
        });
        setRecovery(null);
        setPinDialogOpen(false);
        setEditOpen(false);
        void queryClient.invalidateQueries({ queryKey: ["wallet"] });
        void queryClient.invalidateQueries({ queryKey: ["transactions"] });
        void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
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
    onMutate: () => {
      setVoiceState("THINKING");
      setVoiceError(null);
    },
    onSuccess: (res, variables) => {
      setMessages((prev) => [
        ...prev,
        { id: crypto.randomUUID(), role: "USER", text: variables.text },
        {
          id: res.responseId,
          role: "ASSISTANT",
          text: res.answer,
          responseId: res.responseId,
          outcome: res.outcome,
          reasonCode: res.reasonCode,
          contactOptions: res.contactOptions,
        },
      ]);
      setComposerText("");
      if (res.outcome === "DRAFT_READY" && res.draftId) {
        abortRecoveryPolling();
        setActiveDraftId(res.draftId);
        setConfirmedResult(null);
        setRecovery(null);
        setDraftActionError(null);
        setEditError(null);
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
      setVoiceState("ERROR");
      setVoiceError(err instanceof Error ? err.message : "Không thể gửi yêu cầu.");
    },
  });

  function handleSendText(e?: React.FormEvent) {
    e?.preventDefault();
    const trimmed = composerText.trim();
    if (!trimmed || sendTurnMutation.isPending) {
      return;
    }
    stopTtsPlayback();
    bumpVoiceRevisionAndAbort();
    sendTurnMutation.mutate({ text: trimmed });
  }

  async function handleStartRecording() {
    if (sttQuotaExhausted) {
      return;
    }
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

    setVoiceState("REQUESTING_PERMISSION");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = stream;
      audioChunksRef.current = [];
      const recorder = new MediaRecorder(stream, { mimeType });
      mediaRecorderRef.current = recorder;
      const capturedRevision = voiceRevisionRef.current;

      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) {
          audioChunksRef.current.push(ev.data);
        }
      };

      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        mediaStreamRef.current = null;
        if (capturedRevision !== voiceRevisionRef.current) {
          return;
        }
        const blob = new Blob(audioChunksRef.current, { type: mimeType });
        if (blob.size === 0) {
          setVoiceState("IDLE");
          return;
        }
        setVoiceState("TRANSCRIBING");
        const controller = new AbortController();
        sttAbortRef.current = controller;
        try {
          const stt = await trustPayClient.transcribeAudio(blob, controller.signal);
          if (capturedRevision !== voiceRevisionRef.current) {
            return;
          }
          // Populate editable review box; NEVER auto-submit.
          setComposerText(stt.transcript);
          setVoiceState("TRANSCRIPT_REVIEW");
        } catch (err) {
          if (err instanceof DOMException && err.name === "AbortError") {
            return;
          }
          if (capturedRevision !== voiceRevisionRef.current) {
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
      setVoiceState("ERROR");
      setVoiceError("Không được cấp quyền micro. Bạn vẫn có thể gõ yêu cầu bằng chữ.");
    }
  }

  function handleStopRecording() {
    if (mediaRecorderRef.current?.state === "recording") {
      mediaRecorderRef.current.stop();
    }
  }

  function handleCancelVoice() {
    bumpVoiceRevisionAndAbort();
    if (mediaRecorderRef.current?.state === "recording") {
      mediaRecorderRef.current.stop();
    }
    mediaStreamRef.current?.getTracks().forEach((t) => t.stop());
    mediaStreamRef.current = null;
    setComposerText("");
    setVoiceState("IDLE");
    setVoiceError(null);
  }

  async function handlePlayTts(responseId: string) {
    if (speakingResponseId === responseId) {
      stopTtsPlayback();
      return;
    }
    stopTtsPlayback();
    const controller = new AbortController();
    ttsAbortRef.current = controller;
    const capturedRevision = voiceRevisionRef.current;
    try {
      setVoiceState("SPEAKING");
      setSpeakingResponseId(responseId);
      setVoiceError(null);
      const mp3Blob = await trustPayClient.synthesizeSpeech(responseId, controller.signal);
      if (controller.signal.aborted || capturedRevision !== voiceRevisionRef.current) {
        return;
      }
      const url = URL.createObjectURL(mp3Blob);
      ttsBlobUrlRef.current = url;
      const audio = new Audio(url);
      ttsAudioRef.current = audio;
      audio.onended = () => stopTtsPlayback();
      audio.onerror = () => stopTtsPlayback();
      await audio.play();
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      stopTtsPlayback();
      setVoiceError(
        err instanceof Error ? err.message : "Không phát được giọng đọc tổng hợp. Hãy xem văn bản."
      );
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
      abortRecoveryPolling();
      queryClient.setQueryData(["draft", updated.draftId], updated);
      setRecovery(null);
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
      abortRecoveryPolling();
      setRecovery(null);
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
            const result: ConfirmationResult = {
              operation: tracker.operation,
              draftId: tracker.draftId,
              draftVersion: tracker.draftVersion,
              status: "SUCCEEDED",
              transactionId: tx.transactionId,
              reasonCode: null,
              receipt: tx.receipt,
            };
            setConfirmedResult(result);
            setRecovery(null);
            void queryClient.invalidateQueries({ queryKey: ["wallet"] });
            void queryClient.invalidateQueries({ queryKey: ["draft", tracker.draftId] });
            void queryClient.invalidateQueries({ queryKey: ["transactions"] });
            void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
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
            setConfirmedResult(statusRes);
            setRecovery(null);
            void queryClient.invalidateQueries({ queryKey: ["wallet"] });
            void queryClient.invalidateQueries({ queryKey: ["draft", tracker.draftId] });
            void queryClient.invalidateQueries({ queryKey: ["transactions"] });
            void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
            return;
          }
          if (statusRes.status !== "PENDING") {
            setRecovery({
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
        setRecovery({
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
    mutationFn: async (params: { draft: DraftData; pin: string; idempotencyKey: string }) => {
      return trustPayClient.confirmDraft(params.draft.draftId, params.idempotencyKey, {
        expectedVersion: params.draft.version,
        demoPin: params.pin,
      });
    },
    onMutate: () => {
      setConfirmError(null);
      setDraftActionError(null);
    },
    onSuccess: (res, vars) => {
      setDemoPin("");
      if (res.status === "PENDING") {
        setPinDialogOpen(false);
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
        setRecovery(tracker);
        void runBoundedRecoveryLookup(tracker);
        return;
      }
      setConfirmedResult(res);
      setPinDialogOpen(false);
      setRecovery(null);
      void queryClient.invalidateQueries({ queryKey: ["wallet"] });
      void queryClient.invalidateQueries({ queryKey: ["draft", vars.draft.draftId] });
      void queryClient.invalidateQueries({ queryKey: ["transactions"] });
      void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
    },
    onError: (err, vars) => {
      setDemoPin("");
      void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
      if (err instanceof TrustPayApiError) {
        if (err.status === 401) {
          setPinDialogOpen(false);
          return;
        }
        if (err.confirmation) {
          setPinDialogOpen(false);
          setRecovery({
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
          setRecovery(tracker);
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
    confirmSubmittingRef.current = true;
    const freshKey = crypto.randomUUID();
    confirmDraftMutation.mutate({ draft, pin: demoPin, idempotencyKey: freshKey });
  }

  const activeDraft = draftQuery.data;
  const isRecoveryPendingOrUnknown = Boolean(
    recovery && (recovery.uiState === "PENDING" || recovery.uiState === "UNKNOWN")
  );
  const isTerminalRecovery = Boolean(recovery && !isRecoveryPendingOrUnknown);
  const confirmDisabled =
    !activeDraft ||
    activeDraft.status !== "AWAITING_CONFIRMATION" ||
    activeDraft.confirmationPending ||
    isRecoveryPendingOrUnknown;

  return (
    <div className="grid gap-6 lg:grid-cols-12">
      {/* Left/Center Chat + Voice Thread */}
      <div className="lg:col-span-7 flex flex-col gap-4">
        <Card>
          <CardHeader className="pb-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle className="text-lg">Trợ lý giao dịch TrustPay</CardTitle>
                <CardDescription>
                  Demo audio &amp; Giọng đọc tổng hợp AI (TTS) gửi tới máy chủ để phân tích và không lưu audio thô. Không đọc PIN hoặc thông tin thật.
                </CardDescription>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant={autoReadEnabled ? "default" : "outline"}
                  data-testid="tts-autoread-toggle"
                  aria-pressed={autoReadEnabled}
                  className="h-8 text-xs"
                  onClick={() => setAutoReadEnabled((prev) => !prev)}
                >
                  <Volume2 className="size-3.5 mr-1" />
                  {autoReadEnabled ? "Tự đọc: Bật" : "Tự động đọc phản hồi (tắt mặc định)"}
                </Button>
                <Badge variant="outline">Push-to-talk</Badge>
              </div>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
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

            <div
              aria-live="polite"
              className="min-h-[260px] max-h-[420px] overflow-y-auto space-y-3 rounded-xl border border-border bg-muted/20 p-3"
            >
              {messages.length === 0 ? (
                <p className="text-sm text-muted-foreground text-center py-12">
                  Hãy nhập yêu cầu tiếng Việt hoặc bấm nút Micro để nói. AI sẽ làm rõ và tạo bản nháp tin cậy.
                </p>
              ) : (
                messages.map((msg) => (
                  <div
                    key={msg.id}
                    className={`flex flex-col gap-2 rounded-xl p-3 text-sm ${
                      msg.role === "USER"
                        ? "ml-8 bg-primary text-primary-foreground"
                        : "mr-8 border border-border bg-card"
                    }`}
                  >
                    <p className="whitespace-pre-wrap">{msg.text}</p>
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
                      <div className="flex items-center justify-between pt-1 border-t border-border/50 text-xs text-muted-foreground">
                        <span>{msg.outcome}</span>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          data-testid="tts-play-btn"
                          className="h-8 px-2 gap-1"
                          onClick={() => handlePlayTts(msg.responseId!)}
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
                    )}
                  </div>
                ))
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

            {(voiceState === "RECORDING" ||
              voiceState === "TRANSCRIBING" ||
              voiceState === "TRANSCRIPT_REVIEW") && (
              <div className="flex items-center justify-between rounded-lg border border-accent/50 bg-accent/10 px-3 py-2 text-xs">
                <span>
                  {voiceState === "TRANSCRIPT_REVIEW"
                    ? "Kiểm tra lại transcript trước khi bấm Gửi (không tự động gửi)."
                    : "Đang xử lý giọng nói — nhấn Bỏ hoặc Esc để hủy."}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  data-testid="voice-cancel-btn"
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
                    type="button"
                    variant="destructive"
                    data-testid="voice-stop-btn"
                    className="min-h-11 min-w-11 shrink-0 gap-1.5"
                    onClick={handleStopRecording}
                  >
                    <MicOff className="size-4" />
                    <span>Dừng ({recordSeconds}s/30s)</span>
                  </Button>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    data-testid="voice-record-btn"
                    className="min-h-11 min-w-11 shrink-0 gap-1.5"
                    disabled={
                      sttQuotaExhausted || voiceState === "TRANSCRIBING" || sendTurnMutation.isPending
                    }
                    onClick={handleStartRecording}
                  >
                    {voiceState === "TRANSCRIBING" ? (
                      <Loader2 className="size-4 animate-spin motion-reduce:animate-none" />
                    ) : (
                      <Mic className="size-4 text-accent" />
                    )}
                    <span>
                      {sttQuotaExhausted
                        ? "Hết micro"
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
                    bumpVoiceRevisionAndAbort();
                    setComposerText(e.target.value);
                  }}
                  placeholder="Nhập yêu cầu tiếng Việt (ví dụ: Chuyển cho mẹ 500 nghìn)..."
                  className="min-h-11 flex-1"
                  maxLength={2000}
                />

                <Button
                  type="submit"
                  data-testid="chat-send-btn"
                  className="min-h-11 shrink-0 gap-1.5 bg-primary text-primary-foreground"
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

      {/* Right Column: Trusted Draft Card + Recovery + Receipt */}
      <div className="lg:col-span-5 space-y-4">
        {recovery && isRecoveryPendingOrUnknown && (
          <Card data-testid="recovery-status-card" className="border-amber-500/60">
            <CardHeader className="pb-2">
              <div className="flex items-center gap-2 text-amber-800 dark:text-amber-300">
                <AlertTriangle className="size-4" />
                <CardTitle className="text-base">Trạng thái xác nhận: {recovery.uiState}</CardTitle>
              </div>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              <p>{recovery.detailMessage}</p>
              <Button
                type="button"
                variant="outline"
                data-testid="recovery-recheck-btn"
                disabled={isPollingRecovery}
                className="min-h-10 gap-1.5"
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
          <Card data-testid="terminal-confirmation-card" className="border-destructive/60">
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
                  className="min-h-10 gap-1.5"
                  onClick={() => {
                    setRecovery(null);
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

        <Card data-testid="trusted-draft-card">
          <CardHeader>
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="text-base">Trusted Draft Card</CardTitle>
              {activeDraft && (
                <Badge
                  data-testid="draft-version-badge"
                  variant={activeDraft.status === "SUCCEEDED" ? "default" : "outline"}
                >
                  v{activeDraft.version} · {activeDraft.status}
                </Badge>
              )}
            </div>
            <CardDescription>
              Dữ liệu snapshot đọc trực tiếp từ backend PostgreSQL, không lấy từ câu trả lời LLM.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {!activeDraftId ? (
              <p className="text-sm text-muted-foreground">
                Chưa có bản nháp. Hãy gửi yêu cầu giao dịch ở khung trò chuyện bên trái.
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

                {draftActionError && (
                  <p role="alert" data-testid="draft-action-error" className="text-xs text-destructive">
                    {draftActionError}
                  </p>
                )}

                {activeDraft.status === "AWAITING_CONFIRMATION" && (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      data-testid="edit-draft-btn"
                      className="min-h-11 gap-1.5"
                      onClick={() => {
                        setEditContactId(activeDraft.recipient.id);
                        setEditAmount(String(activeDraft.amountVnd));
                        setEditCartItems(
                          activeDraft.operation === "CINEMA_CHECKOUT" &&
                            "items" in activeDraft.operationDetails
                            ? activeDraft.operationDetails.items.map((item) => ({
                                itemId: item.itemId,
                                displayName: item.displayName,
                                unitPriceVnd: item.unitPriceVnd,
                                quantity: item.quantity,
                              }))
                            : []
                        );
                        setEditNote(activeDraft.note);
                        setEditError(null);
                        setEditOpen(true);
                      }}
                    >
                      <Pencil className="size-4" /> Sửa
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      data-testid="cancel-draft-btn"
                      className="min-h-11 text-destructive"
                      disabled={cancelDraftMutation.isPending}
                      onClick={() => cancelDraftMutation.mutate()}
                    >
                      Hủy
                    </Button>
                    <Button
                      type="button"
                      data-testid="open-pin-dialog-btn"
                      className="min-h-11 flex-1 gap-1.5 bg-accent text-accent-foreground hover:bg-accent/90"
                      disabled={confirmDisabled}
                      onClick={() => {
                        setConfirmError(null);
                        setDemoPin("");
                        setPinDialogOpen(true);
                      }}
                    >
                      <CheckCircle2 className="size-4" />
                      <span>Xác thực &amp; thanh toán</span>
                    </Button>
                  </div>
                )}
              </div>
            ) : null}
          </CardContent>
        </Card>
      </div>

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

      {/* Isolated Demo PIN Confirmation Dialog */}
      <Dialog open={pinDialogOpen} onOpenChange={setPinDialogOpen}>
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
            {confirmError && (
              <p role="alert" data-testid="confirm-error" className="text-xs text-destructive">
                {confirmError}
              </p>
            )}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setPinDialogOpen(false)}>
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
    <Suspense fallback={<div className="text-sm text-muted-foreground">Đang tải trợ lý...</div>}>
      <AssistantWorkspaceInner />
    </Suspense>
  );
}
