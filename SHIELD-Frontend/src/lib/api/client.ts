import { ShieldApiError, mapReasonToVietnamese } from "@/lib/api/errors";
import type {
  ApiEnvelope,
  ApiErrorEnvelope,
  ConfirmationResult,
  ContactOption,
  CursorPage,
  DraftData,
  Operation,
  PolicyDecision,
  ReceiptDto,
  SecurityEventItem,
  StandingMandateView,
  UserProfile,
  WalletActivityItem,
  WalletBillItem,
  TransactionSummaryItem,
  TurnRequest,
  TurnResponseData,
  WalletData,
} from "@/lib/api/types";

export type RequestDeadlineKind = "read" | "confirm" | "chat" | "voice";

const DEADLINE_MS: Record<RequestDeadlineKind, number> = {
  read: 5_000,
  confirm: 8_000,
  chat: 35_000,
  voice: 15_000,
};

let globalAuthRequiredHandler: (() => void) | null = null;

export function setGlobalAuthRequiredHandler(handler: (() => void) | null): void {
  globalAuthRequiredHandler = handler;
}

function handleUnauthorized(path: string): void {
  if (path !== "/api/v1/auth/login" && path !== "/api/v1/auth/register") {
    globalAuthRequiredHandler?.();
  }
}

async function requestJson<T>(
  path: string,
  options: {
    method: "GET" | "POST" | "PATCH" | "DELETE";
    deadlineKind: RequestDeadlineKind;
    body?: unknown;
    headers?: Record<string, string>;
    signal?: AbortSignal;
  }
): Promise<T> {
  const isMutation = options.method !== "GET";
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(options.headers ?? {}),
  };
  if (isMutation) {
    headers["X-Shield-Request"] = "web";
  }
  let bodyInit: BodyInit | undefined;
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    bodyInit = JSON.stringify(options.body);
  }

  const timeoutSignal = AbortSignal.timeout(DEADLINE_MS[options.deadlineKind]);
  const combinedSignal = options.signal
    ? AbortSignal.any([options.signal, timeoutSignal])
    : timeoutSignal;

  let response: Response;
  try {
    response = await fetch(path, {
      method: options.method,
      credentials: "same-origin",
      cache: "no-store",
      headers,
      body: bodyInit,
      signal: combinedSignal,
    });
  } catch (err) {
    if (options.signal?.aborted) {
      throw err;
    }
    throw new ShieldApiError({
      status: 0,
      code: "NETWORK_OR_TIMEOUT",
      message: "Không thể kết nối tới máy chủ hoặc quá thời gian chờ.",
      isNetworkOrTimeout: true,
    });
  }

  const requestId = response.headers.get("X-Request-Id");
  const retryHeader = response.headers.get("Retry-After");
  const retryAfter = retryHeader ? Number.parseInt(retryHeader, 10) : null;

  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    throw new ShieldApiError({
      status: response.status,
      code: "INVALID_GATEWAY_RESPONSE",
      message: "Phản hồi từ máy chủ không đọc được.",
      requestId,
      isNetworkOrTimeout: true,
    });
  }

  if (!response.ok) {
    const errEnv = payload as ApiErrorEnvelope;
    const code = errEnv?.error?.code ?? "INTERNAL_ERROR";
    if (response.status === 401) {
      handleUnauthorized(path);
    }
    throw new ShieldApiError({
      status: response.status,
      code,
      message: mapReasonToVietnamese(code, errEnv?.error?.message),
      requestId: errEnv?.meta?.requestId ?? requestId,
      retryAfter: Number.isFinite(retryAfter) ? retryAfter : null,
      confirmation: errEnv?.error?.confirmation,
    });
  }

  return (payload as ApiEnvelope<T>).data;
}

export interface SecurityEventsQueryParams {
  cursor?: string;
  correlationId?: string;
  decision?: PolicyDecision;
  limit?: number;
}

export const shieldClient = {
  me(signal?: AbortSignal): Promise<UserProfile> {
    return requestJson("/api/v1/auth/me", { method: "GET", deadlineKind: "read", signal });
  },

  login(body: { email: string; password: string }): Promise<{ user: UserProfile; expiresAt: string }> {
    return requestJson("/api/v1/auth/login", { method: "POST", deadlineKind: "confirm", body });
  },

  register(body: { email: string; displayName: string; password: string; pin: string }): Promise<{ user: UserProfile; expiresAt: string }> {
    return requestJson("/api/v1/auth/register", { method: "POST", deadlineKind: "confirm", body });
  },

  logout(): Promise<{ loggedOut: boolean }> {
    return requestJson("/api/v1/auth/logout", { method: "POST", deadlineKind: "read" });
  },

  changePassword(body: { currentPassword: string; newPassword: string }): Promise<{ updated: boolean }> {
    return requestJson("/api/v1/auth/change-password", { method: "POST", deadlineKind: "confirm", body });
  },

  changePin(body: { currentPin: string; newPin: string }): Promise<{ updated: boolean }> {
    return requestJson("/api/v1/auth/change-pin", { method: "POST", deadlineKind: "confirm", body });
  },

  getWallet(): Promise<WalletData> {
    return requestJson("/api/v1/wallet", { method: "GET", deadlineKind: "read" });
  },

  getContacts(q?: string): Promise<{ items: ContactOption[] }> {
    const query = q ? `?q=${encodeURIComponent(q.trim())}` : "";
    return requestJson<{ items: ContactOption[] }>(`/api/v1/contacts${query}`, {
      method: "GET",
      deadlineKind: "read",
    });
  },

  addContact(body: { displayName: string; recipientEmail: string }): Promise<ContactOption> {
    return requestJson("/api/v1/contacts", { method: "POST", deadlineKind: "read", body });
  },

  deleteContact(contactId: string): Promise<{ deleted: boolean }> {
    return requestJson(`/api/v1/contacts/${encodeURIComponent(contactId)}`, {
      method: "DELETE",
      deadlineKind: "read",
    });
  },

  topUpWallet(amountVnd: number): Promise<WalletData & { topupId: string; amountVnd: number }> {
    return requestJson("/api/v1/wallet/topup", { method: "POST", deadlineKind: "confirm", body: { amountVnd } });
  },

  getWalletBills(): Promise<{ items: WalletBillItem[] }> {
    return requestJson("/api/v1/wallet/bills", { method: "GET", deadlineKind: "read" });
  },

  getWalletActivity(limit: number): Promise<{ items: WalletActivityItem[] }> {
    return requestJson(`/api/v1/wallet/activity?limit=${limit}`, { method: "GET", deadlineKind: "read" });
  },

  createConversation(): Promise<{ conversationId: string; createdAt: string }> {
    return requestJson<{ conversationId: string; createdAt: string }>("/api/v1/conversations", {
      method: "POST",
      deadlineKind: "read",
    });
  },

  sendMessage(conversationId: string, body: TurnRequest): Promise<TurnResponseData> {
    return requestJson<TurnResponseData>(`/api/v1/conversations/${conversationId}/messages`, {
      method: "POST",
      deadlineKind: "chat",
      body,
    });
  },

  async transcribeAudio(
    audioBlob: Blob,
    signal?: AbortSignal
  ): Promise<{ transcript: string; durationMs: number }> {
    const form = new FormData();
    form.append("audio", audioBlob, "voice.webm");
    const timeoutSignal = AbortSignal.timeout(DEADLINE_MS.voice);
    const combinedSignal = signal ? AbortSignal.any([signal, timeoutSignal]) : timeoutSignal;
    let res: Response;
    try {
      res = await fetch("/api/v1/voice/transcriptions", {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-Shield-Request": "web" },
        body: form,
        signal: combinedSignal,
      });
    } catch (err) {
      if (signal?.aborted) {
        throw err;
      }
      throw new ShieldApiError({
        status: 0,
        code: "PROVIDER_TIMEOUT",
        message: "Hết thời gian xử lý giọng nói. Bạn có thể nhập bằng chữ.",
        isNetworkOrTimeout: true,
      });
    }
    const retryHeader = res.headers.get("Retry-After");
    const retryAfter = retryHeader ? Number.parseInt(retryHeader, 10) : null;
    const json = (await res.json()) as
      | ApiEnvelope<{ transcript: string; durationMs: number }>
      | ApiErrorEnvelope;
    if (!res.ok) {
      if (res.status === 401) {
        handleUnauthorized("/api/v1/voice/transcriptions");
      }
      const err = json as ApiErrorEnvelope;
      throw new ShieldApiError({
        status: res.status,
        code: err.error?.code ?? "AUDIO_INVALID",
        message: mapReasonToVietnamese(err.error?.code, err.error?.message),
        requestId: err.meta?.requestId ?? res.headers.get("X-Request-Id"),
        retryAfter: Number.isFinite(retryAfter) ? retryAfter : null,
      });
    }
    return (json as ApiEnvelope<{ transcript: string; durationMs: number }>).data;
  },

  async synthesizeSpeech(responseId: string, signal?: AbortSignal): Promise<Blob> {
    const timeoutSignal = AbortSignal.timeout(DEADLINE_MS.voice);
    const combinedSignal = signal ? AbortSignal.any([signal, timeoutSignal]) : timeoutSignal;
    let res: Response;
    try {
      res = await fetch("/api/v1/voice/speech", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          Accept: "audio/mpeg, application/json",
          "X-Shield-Request": "web",
        },
        body: JSON.stringify({ responseId }),
        signal: combinedSignal,
      });
    } catch (err) {
      if (signal?.aborted) {
        throw err;
      }
      throw new ShieldApiError({
        status: 0,
        code: "PROVIDER_TIMEOUT",
        message: "Hết thời gian tổng hợp giọng đọc. Hãy xem nội dung văn bản.",
        isNetworkOrTimeout: true,
      });
    }
    if (!res.ok) {
      if (res.status === 401) {
        handleUnauthorized("/api/v1/voice/speech");
      }
      const retryHeader = res.headers.get("Retry-After");
      const retryAfter = retryHeader ? Number.parseInt(retryHeader, 10) : null;
      const err = (await res.json()) as ApiErrorEnvelope;
      throw new ShieldApiError({
        status: res.status,
        code: err.error?.code ?? "PROVIDER_UNAVAILABLE",
        message: mapReasonToVietnamese(err.error?.code, err.error?.message),
        requestId: err.meta?.requestId ?? res.headers.get("X-Request-Id"),
        retryAfter: Number.isFinite(retryAfter) ? retryAfter : null,
      });
    }
    return res.blob();
  },

  getDraft(draftId: string): Promise<DraftData> {
    return requestJson<DraftData>(`/api/v1/drafts/${draftId}`, {
      method: "GET",
      deadlineKind: "read",
    });
  },

  patchDraft(
    draftId: string,
    body: {
      expectedVersion: number;
      note?: string;
      contactId?: string;
      amountVnd?: number;
      cartItems?: Array<{ itemId: string; quantity: number }>;
    }
  ): Promise<DraftData> {
    return requestJson<DraftData>(`/api/v1/drafts/${draftId}`, {
      method: "PATCH",
      deadlineKind: "read",
      body,
    });
  },

  cancelDraft(
    draftId: string,
    expectedVersion: number
  ): Promise<{ draftId: string; version: number; status: "CANCELLED" }> {
    return requestJson(`/api/v1/drafts/${draftId}/cancel`, {
      method: "POST",
      deadlineKind: "read",
      body: { expectedVersion },
    });
  },

  confirmDraft(
    draftId: string,
    idempotencyKey: string,
    body: { expectedVersion: number; demoPin: string }
  ): Promise<ConfirmationResult> {
    return requestJson<ConfirmationResult>(`/api/v1/drafts/${draftId}/confirm`, {
      method: "POST",
      deadlineKind: "confirm",
      headers: { "Idempotency-Key": idempotencyKey },
      body,
    });
  },

  getConfirmationStatus(
    operation: Operation,
    idempotencyKey: string,
    signal?: AbortSignal
  ): Promise<ConfirmationResult> {
    return requestJson<ConfirmationResult>(
      `/api/v1/confirmations/status?operation=${encodeURIComponent(operation)}`,
      {
        method: "GET",
        deadlineKind: "read",
        headers: { "Idempotency-Key": idempotencyKey },
        signal,
      }
    );
  },

  getTransaction(
    transactionId: string,
    signal?: AbortSignal
  ): Promise<{ transactionId: string; status: "SUCCEEDED"; receipt: ReceiptDto }> {
    return requestJson(`/api/v1/transactions/${transactionId}`, {
      method: "GET",
      deadlineKind: "read",
      signal,
    });
  },

  listTransactions(cursor?: string): Promise<{ items: TransactionSummaryItem[]; page: CursorPage }> {
    const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
    return requestJson(`/api/v1/transactions${query}`, {
      method: "GET",
      deadlineKind: "read",
    });
  },

  listSecurityEvents(
    paramsOrCursor?: SecurityEventsQueryParams | string
  ): Promise<{ items: SecurityEventItem[]; page: CursorPage }> {
    const params: SecurityEventsQueryParams =
      typeof paramsOrCursor === "string"
        ? { cursor: paramsOrCursor }
        : (paramsOrCursor ?? {});
    const search = new URLSearchParams();
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.cursor) search.set("cursor", params.cursor);
    if (params.correlationId) search.set("correlationId", params.correlationId);
    if (params.decision) search.set("decision", params.decision);
    const qs = search.toString();
    return requestJson(`/api/v1/security/events${qs ? `?${qs}` : ""}`, {
      method: "GET",
      deadlineKind: "read",
    });
  },

  // Tiered Autonomy (30/11/2026): standing mandates for electricity bill auto-pay (API §5.8).
  listAutopayMandates(signal?: AbortSignal): Promise<{ items: StandingMandateView[] }> {
    return requestJson("/api/v1/autopay-mandates", {
      method: "GET",
      deadlineKind: "read",
      signal,
    });
  },

  createAutopayMandate(
    idempotencyKey: string,
    body: { merchantId: string; billType: "ELECTRICITY"; maxAmountVnd: number; demoPin: string }
  ): Promise<StandingMandateView> {
    return requestJson<StandingMandateView>("/api/v1/autopay-mandates", {
      method: "POST",
      deadlineKind: "confirm",
      headers: { "Idempotency-Key": idempotencyKey },
      body,
    });
  },

  revokeAutopayMandate(standingMandateId: string): Promise<StandingMandateView> {
    return requestJson<StandingMandateView>(
      `/api/v1/autopay-mandates/${standingMandateId}/revoke`,
      { method: "POST", deadlineKind: "read" }
    );
  },
};
