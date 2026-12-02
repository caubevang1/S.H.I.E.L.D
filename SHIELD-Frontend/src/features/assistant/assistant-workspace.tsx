"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useEffect, useEffectEvent, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { ShieldGlassBoxDrawer } from "@/features/shield/shield-glassbox-drawer";
import {
  AUTOPAY_QUERY_KEY,
  AutopaySetupCard,
  MandateCheckBanner,
  MandateExecutionBadge,
} from "@/features/autopay/autopay-cards";
import { useAssistantEntry } from "@/features/assistant/assistant-entry";
import { AssistantDockSpace, ChatComposer } from "@/features/assistant/chat-composer";
import { ConversationThread, type ChatMessage } from "@/features/assistant/conversation-thread";
import { useAssistantVoice } from "@/features/assistant/use-assistant-voice";
import { usePreference } from "@/features/account/preferences";
import { SpendingPlanCard } from "@/features/steward/spending-plan-card";
import { DraftReview } from "@/features/transactions/draft-review";
import { TransactionReceiptCard } from "@/features/transactions/transaction-receipt-card";
import { shieldClient } from "@/lib/api/client";
import { ShieldApiError, mapReasonToVietnamese } from "@/lib/api/errors";
import type {
  ConfirmationResult,
  ContactOption,
  DraftData,
  ReceiptDto,
  ShieldTraceSummary,
  SpendingPlanView,
  UiConfirmationState,
} from "@/lib/api/types";
import { formatVnd } from "@/lib/format";
import { cn } from "@/lib/utils";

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

const INTENT_HINTS: Record<string, string> = {
  transfer: "Bạn muốn chuyển cho ai và bao nhiêu?",
  bill: "Bạn muốn xem hay thanh toán hóa đơn điện?",
  plan: "Bạn muốn để dành bao nhiêu và dự định chi những khoản nào?",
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

export function AssistantWorkspace() {
  const searchParams = useSearchParams();
  const { takeEntry } = useAssistantEntry();
  const entryId = searchParams.get("entry");
  const queryClient = useQueryClient();

  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [composerText, setComposerText] = useState("");
  const intent = searchParams.get("intent") ?? "";
  const hint = Object.hasOwn(INTENT_HINTS, intent) ? INTENT_HINTS[intent] : null;
  const [pendingTurnText, setPendingTurnText] = useState<string | null>(null);
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);
  const [planReply, setPlanReply] = useState<{ responseId: string; plan: SpendingPlanView } | null>(null);

  // Senior Accessibility Mode (UP-13)
  const seniorMode = usePreference("largeText");

  // Glass-Box Inspector Drawer (UP-07)
  const [glassBoxOpen, setGlassBoxOpen] = useState(false);
  const [glassBoxTarget, setGlassBoxTarget] = useState<{
    correlationId: string | null;
    summary: ShieldTraceSummary | null;
  }>({ correlationId: null, summary: null });

  const autoReadEnabled = usePreference("autoRead");
  const voice = useAssistantVoice(setComposerText);
  const {
    setVoiceState, setVoiceError, speakingResponseId, stopTtsPlayback,
    bumpVoiceRevisionAndAbort, handlePlayTts,
  } = voice;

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
  const [pinDraftKey, setPinDraftKey] = useState<string | null>(null);
  const [demoPin, setDemoPin] = useState("");
  const [confirmError, setConfirmError] = useState<string | null>(null);
  const [recovery, setRecovery] = useState<RecoveryTracker | null>(null);
  const [isPollingRecovery, setIsPollingRecovery] = useState(false);
  const [confirmedResult, setConfirmedResult] = useState<ConfirmationResult | null>(null);
  // Tiered Autonomy: receipts of bills paid inside a standing mandate, keyed by reply id.
  const [mandateReceipts, setMandateReceipts] = useState<Record<string, ReceiptDto>>({});

  const recoveryAbortRef = useRef<AbortController | null>(null);
  const recoveryInFlightRef = useRef(false);
  const confirmSubmittingRef = useRef(false);
  const recoveryRef = useRef<RecoveryTracker | null>(null);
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
    queryFn: () => shieldClient.getDraft(activeDraftId!),
    enabled: Boolean(activeDraftId),
  });

  const contactsQuery = useQuery({
    queryKey: ["contacts"],
    queryFn: () => shieldClient.getContacts(),
    enabled: editOpen && activeDraftId !== null,
  });

  const activeDraft = draftQuery.data;
  const activeDraftAckKey = activeDraft ? `${activeDraft.draftId}:${activeDraft.version}` : null;
  const pinDraftChanged = pinDraftKey !== null && pinDraftKey !== activeDraftAckKey;
  const planBreachAck = activeDraftAckKey !== null && planBreachAckKey === activeDraftAckKey;

  function abortRecoveryPolling() {
    recoveryAbortRef.current?.abort();
    recoveryAbortRef.current = null;
    recoveryInFlightRef.current = false;
    setIsPollingRecovery(false);
  }

  useEffect(() => {
    return () => {
      recoveryAbortRef.current?.abort();
      pendingPinRef.current = "";
    };
  }, []);

  async function ensureConversationId(): Promise<string> {
    if (conversationId) {
      return conversationId;
    }
    const created = await shieldClient.createConversation();
    setConversationId(created.conversationId);
    return created.conversationId;
  }

  function applyConfirmedSuccess(result: ConfirmationResult) {
    setConfirmedResult(result);
    setPlanReply((prev) => {
      if (!prev) return null;
      const plan = reconcilePlanWithConfirmedReceipt(prev.plan, result.receipt);
      return plan ? { ...prev, plan } : null;
    });
    updateRecovery(null);
    setPinDraftKey(null);
    setDemoPin("");
    pendingPinRef.current = "";
    setEditOpen(false);
    void queryClient.invalidateQueries({ queryKey: ["wallet"] });
    void queryClient.invalidateQueries({ queryKey: ["draft", result.draftId] });
    void queryClient.invalidateQueries({ queryKey: ["walletActivity"] });
    void queryClient.invalidateQueries({ queryKey: ["walletBills"] });
    void queryClient.invalidateQueries({ queryKey: ["securityEvents"] });
  }

  async function syncCommittedReceiptFromDraft(draftId: string) {
    try {
      const latest = await shieldClient.getDraft(draftId);
      queryClient.setQueryData(["draft", draftId], latest);
      if (latest.status === "SUCCEEDED" && latest.transactionId) {
        const tx = await shieldClient.getTransaction(latest.transactionId);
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
      return shieldClient.sendMessage(cid, {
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
          draftId: res.outcome === "DRAFT_READY" ? res.draftId : null,
          correlationId: res.correlationId,
          outcome: res.outcome,
          reasonCode: res.reasonCode,
          contactOptions: res.contactOptions,
          riskSignals: res.riskSignals ?? [],
          shieldTraceSummary: res.shieldTraceSummary ?? null,
          transactionId: res.transactionId,
          autopayProposal: res.autopayProposal,
          mandateExecution: res.mandateExecution,
          mandateCheck: res.mandateCheck,
        },
      ]);
      if (res.outcome === "EXECUTED_WITHIN_MANDATE" && res.transactionId) {
        const replyId = res.responseId;
        void shieldClient
          .getTransaction(res.transactionId)
          .then((tx) => setMandateReceipts((prev) => ({ ...prev, [replyId]: tx.receipt })))
          .catch(() => undefined);
        void queryClient.invalidateQueries({ queryKey: ["wallet"] });
        void queryClient.invalidateQueries({ queryKey: ["walletActivity"] });
        void queryClient.invalidateQueries({ queryKey: ["walletBills"] });
      }
      if (res.outcome === "AUTOPAY_SETUP_READY" || res.outcome === "EXECUTED_WITHIN_MANDATE") {
        void queryClient.invalidateQueries({ queryKey: AUTOPAY_QUERY_KEY });
      }
      if (res.spendingPlan !== undefined) {
        setPlanReply(res.spendingPlan ? { responseId: res.responseId, plan: res.spendingPlan } : null);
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
    onError: (err, variables) => {
      if (!variables.selectedContactId) {
        setComposerText((current) => current || variables.text);
      }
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

  const sendHomeEntry = useEffectEvent((id: string) => {
    if (sendTurnMutation.isPending) return;
    const text = takeEntry(id);
    if (text) submitPromptText(text);
  });

  const turnPending = sendTurnMutation.isPending;
  useEffect(() => {
    if (entryId && !turnPending) sendHomeEntry(entryId);
  }, [entryId, turnPending]);

  function handleSendText(e?: React.FormEvent) {
    e?.preventDefault();
    submitPromptText(composerText);
  }

  const patchDraftMutation = useMutation({
    mutationFn: async () => {
      const draft = draftQuery.data;
      if (!draft) {
        throw new Error("Không có bản nháp");
      }
      if (draft.operation === "CINEMA_CHECKOUT") {
        return shieldClient.patchDraft(draft.draftId, {
          expectedVersion: draft.version,
          note: editNote.trim(),
          cartItems: editCartItems.map((item) => ({
            itemId: item.itemId,
            quantity: item.quantity,
          })),
        });
      }
      if (draft.operation === "PAY_BILL") {
        return shieldClient.patchDraft(draft.draftId, {
          expectedVersion: draft.version,
          note: editNote.trim(),
        });
      }
      const parsedAmount = editAmount.trim() ? Number.parseInt(editAmount.trim(), 10) : undefined;
      const nextContactId =
        editContactId && editContactId !== draft.recipient.id ? editContactId : undefined;
      return shieldClient.patchDraft(draft.draftId, {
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
      if (err instanceof ShieldApiError && activeDraftId) {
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
      return shieldClient.cancelDraft(draft.draftId, draft.version);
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
      if (err instanceof ShieldApiError && activeDraftId) {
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
            const tx = await shieldClient.getTransaction(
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

          const statusRes = await shieldClient.getConfirmationStatus(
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
          if (err instanceof ShieldApiError && err.status === 401) {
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
    }) => {
      // R1-07: Keep Demo PIN out of TanStack Query mutation variables/cache.
      const pin = pendingPinRef.current;
      pendingPinRef.current = "";
      return shieldClient.confirmDraft(
        params.draft.draftId,
        params.idempotencyKey,
        {
          expectedVersion: params.draft.version,
          demoPin: pin,
        },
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
        setPinDraftKey(null);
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
      if (err instanceof ShieldApiError) {
        if (err.status === 401) {
          setPinDraftKey(null);
          return;
        }
        if (err.confirmation) {
          setPinDraftKey(null);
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
          setPinDraftKey(null);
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
    if (!draft || pinDraftChanged || confirmDisabled) {
      setConfirmError("Thông tin giao dịch đã thay đổi. Hãy kiểm tra và mở lại xác nhận.");
      return;
    }
    if (!/^[0-9]{6}$/.test(demoPin)) {
      setConfirmError("Vui lòng nhập đủ 6 chữ số của mã PIN.");
      return;
    }
    const submittedPin = demoPin;
    setDemoPin("");
    pendingPinRef.current = submittedPin;
    confirmSubmittingRef.current = true;
    const freshKey = crypto.randomUUID();
    confirmDraftMutation.mutate({ draft, idempotencyKey: freshKey });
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

  function openShieldDetails(correlationId: string, summary: ShieldTraceSummary | null) {
    setGlassBoxTarget({ correlationId, summary });
    setGlassBoxOpen(true);
  }

  const isRecoveryPendingOrUnknown = Boolean(
    recovery && (recovery.uiState === "PENDING" || recovery.uiState === "UNKNOWN")
  );
  const isTerminalRecovery = Boolean(recovery && !isRecoveryPendingOrUnknown);
  const showDraft = Boolean(activeDraftId && activeDraftId !== confirmedResult?.draftId);
  const reviewTarget = showDraft && activeDraft?.status === "AWAITING_CONFIRMATION" ? "review-transaction" : null;
  const requiresPlanAck = Boolean(activeDraft?.planImpact?.exceedsAvailableAfterReserve);
  const confirmDisabled =
    !activeDraft ||
    activeDraft.status !== "AWAITING_CONFIRMATION" ||
    activeDraft.confirmationPending ||
    isRecoveryPendingOrUnknown ||
    (requiresPlanAck && !planBreachAck);

  function renderTurnResults(message: ChatMessage, latestForDraft: boolean) {
    const plan = planReply?.responseId === message.id ? planReply.plan : null;
    const turnRecovery = latestForDraft && recovery?.draftId === message.draftId ? recovery : null;
    const receipt = latestForDraft && confirmedResult?.draftId === message.draftId ? confirmedResult?.receipt : null;
    const review = latestForDraft && showDraft && activeDraftId === message.draftId;
    const autopayProposal = message.outcome === "AUTOPAY_SETUP_READY" ? message.autopayProposal : undefined;
    const mandateExecution = message.mandateExecution;
    const mandateReceipt = mandateReceipts[message.id];
    const mandateCheck = review ? message.mandateCheck : undefined;
    if (!plan && !turnRecovery && !receipt && !review && !autopayProposal && !mandateExecution) {
      return null;
    }

    return (
      <div className="mt-2.5 space-y-2.5">
        {autopayProposal && <AutopaySetupCard proposal={autopayProposal} seniorMode={seniorMode} />}
        {mandateExecution && <MandateExecutionBadge execution={mandateExecution} />}
        {mandateReceipt && <TransactionReceiptCard receipt={mandateReceipt} />}
        {mandateCheck && <MandateCheckBanner check={mandateCheck} />}
        {plan && (
          <SpendingPlanCard
            plan={plan}
            pendingStatusOverride={isRecoveryPendingOrUnknown && recovery?.operation === "PAY_BILL"}
            seniorMode={seniorMode}
          />
        )}
        {turnRecovery && isRecoveryPendingOrUnknown && (
          <Card id="verify-confirmation" tabIndex={-1} data-testid="recovery-status-card" data-state={turnRecovery.uiState} className="scroll-mt-4 border-amber-500/60 border-2">
            <CardHeader className="pb-2">
              <div className="flex items-center gap-2 text-amber-800 dark:text-amber-300">
                <AlertTriangle className="size-4" />
                <CardTitle className="text-base">Đang kiểm tra giao dịch</CardTitle>
              </div>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              <p className="font-mono text-xs text-muted-foreground" data-testid="recovery-draft-ref">
                Bản nháp đang tra cứu: {turnRecovery.draftId.slice(0, 8)} · v{turnRecovery.draftVersion}
              </p>
              <p>{turnRecovery.detailMessage}</p>
              <Button
                type="button"
                variant="outline"
                data-testid="recovery-recheck-btn"
                disabled={isPollingRecovery}
                className={cn("min-h-10 gap-1.5", seniorMode && "min-h-12")}
                onClick={() => void runBoundedRecoveryLookup(turnRecovery)}
              >
                <RefreshCw className={`size-4 ${isPollingRecovery ? "animate-spin" : ""}`} />
                <span>
                  {isPollingRecovery
                    ? "Đang kiểm tra…"
                    : "Kiểm tra lại"}
                </span>
              </Button>
            </CardContent>
          </Card>
        )}

        {turnRecovery && isTerminalRecovery && (
          <Card data-testid="terminal-confirmation-card" data-state={turnRecovery.uiState} className="border-destructive/60 border-2">
            <CardHeader className="pb-2">
              <div className="flex items-center gap-2 text-destructive">
                <AlertTriangle className="size-4" />
                <CardTitle className="text-base">Giao dịch chưa hoàn tất</CardTitle>
              </div>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              {turnRecovery.reasonCode && (
                <p className="font-mono text-xs text-muted-foreground">
                  Mã lý do: {turnRecovery.reasonCode}
                </p>
              )}
              <p>{turnRecovery.detailMessage}</p>
              {turnRecovery.reasonCode === "SNAPSHOT_CHANGED" && turnRecovery.draftId === activeDraftId && (
                <Button
                  type="button"
                  variant="outline"
                  data-testid="reload-draft-btn"
                  className={cn("min-h-10 gap-1.5", seniorMode && "min-h-12")}
                  onClick={() => {
                    updateRecovery(null);
                    void queryClient.invalidateQueries({ queryKey: ["draft", turnRecovery.draftId] });
                  }}
                >
                  <RefreshCw className="size-4" />
                  <span>Tải lại bản nháp mới</span>
                </Button>
              )}
            </CardContent>
          </Card>
        )}

        {receipt && <TransactionReceiptCard receipt={receipt} />}

        {review && (
          <DraftReview
            draft={activeDraft} loading={draftQuery.isLoading} loadError={draftQuery.error?.message}
            actionError={draftActionError} recoveryPending={isRecoveryPendingOrUnknown}
            recoveryTarget={isRecoveryPendingOrUnknown && !turnRecovery ? "verify-confirmation" : null}
            cancelPending={cancelDraftMutation.isPending} confirmDisabled={confirmDisabled}
            reserveAccepted={planBreachAck} seniorMode={seniorMode}
            revealActions={message.id === messages.at(-1)?.id && !pendingTurnText}
            onReload={() => void draftQuery.refetch()} onEdit={openEditDialog}
            onCancel={() => cancelDraftMutation.mutate()}
            onConfirm={() => {
              if (confirmDisabled) return;
              setConfirmError(null);
              setDemoPin("");
              pendingPinRef.current = "";
              setPinDraftKey(activeDraftAckKey);
            }}
            onAcceptReserve={(accepted) => setPlanBreachAckKey(accepted ? activeDraftAckKey : null)}
            onInspect={(correlationId) => openShieldDetails(correlationId, null)}
          />
        )}
      </div>
    );
  }

  return (
    <div className={cn("assistant-workspace mx-auto max-w-3xl space-y-4", seniorMode && "text-[18px] leading-relaxed")}>
      <header className="flex items-center gap-3">
        <span className="grid size-11 shrink-0 place-items-center rounded-2xl bg-secondary text-foreground ring-1 ring-border/70">
          <Sparkles className="size-5" aria-hidden="true" />
        </span>
        <h1 className="text-2xl font-bold tracking-tight sm:text-[28px]">Trợ lý AI</h1>
      </header>

      <div className="min-w-0 md:overflow-hidden md:rounded-[24px] md:bg-card md:ring-1 md:ring-border/90">
        <ConversationThread
          messages={messages}
          pendingText={pendingTurnText}
          hint={hint}
          seniorMode={seniorMode}
          speakingResponseId={speakingResponseId}
          onSelectContact={(contact: ContactOption) => {
            if (sendTurnMutation.isPending) return;
            stopTtsPlayback();
            bumpVoiceRevisionAndAbort();
            sendTurnMutation.mutate({
              text: `Chọn ${contact.displayName} (${contact.maskedAccount})`,
              selectedContactId: contact.contactId,
            });
          }}
          onPlay={(responseId) => void handlePlayTts(responseId)}
          onInspect={openShieldDetails}
          renderResults={renderTurnResults}
        />
        <AssistantDockSpace reviewTarget={reviewTarget}>
          <ChatComposer text={composerText} seniorMode={seniorMode} pending={sendTurnMutation.isPending}
            reviewTarget={reviewTarget}
            voice={voice} onSubmit={handleSendText}
            onTextChange={(text) => {
              bumpVoiceRevisionAndAbort();
              setComposerText(text);
            }} />
        </AssistantDockSpace>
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
        <DialogContent mobileSheet showCloseButton={false}>
          <DialogHeader>
            <DialogTitle>Sửa giao dịch</DialogTitle>
            <DialogDescription>
              Kiểm tra lại thông tin giao dịch sau khi lưu thay đổi.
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
                    className="mt-1 flex h-11 w-full min-w-0 rounded-[14px] border border-input bg-card px-3 py-2 text-base"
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
              Lưu thay đổi
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={pinDraftKey !== null}
        onOpenChange={(open) => {
          if (open || confirmSubmittingRef.current) return;
          setDemoPin("");
          pendingPinRef.current = "";
          setPinDraftKey(null);
        }}
      >
        <DialogContent mobileSheet showCloseButton={!confirmDraftMutation.isPending}>
          <DialogHeader>
            <DialogTitle>Xác nhận bằng mã PIN</DialogTitle>
            <DialogDescription>
              Kiểm tra người nhận và tổng tiền, sau đó nhập mã PIN thanh toán của bạn.
            </DialogDescription>
          </DialogHeader>
          {activeDraft && (
            <div className="space-y-2 rounded-2xl bg-muted p-3.5 text-sm ring-1 ring-border/70">
              <div className="flex justify-between gap-3">
                <span className="shrink-0 text-muted-foreground">Người nhận</span>
                <span className="min-w-0 break-words text-right font-semibold text-foreground">{activeDraft.recipient.displayName}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-muted-foreground">Tổng tiền</span>
                <span className="font-bold text-foreground tabular-nums">{formatVnd(activeDraft.totalVnd)}</span>
              </div>
            </div>
          )}
          <form onSubmit={handleConfirmSubmit} className="space-y-3">
            <div>
              <label htmlFor="demo-pin-input" className="text-xs font-medium">
                Mã PIN (6 chữ số)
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

            {pinDraftChanged && (
              <p role="alert" className="text-xs text-destructive">Thông tin đã thay đổi. Hãy đóng cửa sổ này và kiểm tra lại giao dịch.</p>
            )}

            {confirmError && (
              <p role="alert" data-testid="confirm-error" className="text-xs text-destructive">
                {confirmError}
              </p>
            )}
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                disabled={confirmDraftMutation.isPending}
                onClick={() => {
                  if (confirmSubmittingRef.current) return;
                  setDemoPin("");
                  pendingPinRef.current = "";
                  setPinDraftKey(null);
                }}
              >
                Hủy
              </Button>
              <Button
                type="submit"
                data-testid="confirm-pin-submit-btn"
                disabled={confirmDraftMutation.isPending || pinDraftChanged || confirmDisabled}
                className="min-h-12"
              >
                {confirmDraftMutation.isPending ? "Đang xác nhận..." : "Xác nhận"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

