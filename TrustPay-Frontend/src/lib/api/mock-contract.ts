import { TrustPayApiError } from "@/lib/api/errors";
import type {
  ConfirmationResult,
  ContactOption,
  DraftData,
  ReceiptDto,
  SecurityEventItem,
  TransactionSummaryItem,
  TurnRequest,
  TurnResponseData,
  WalletData,
} from "@/lib/api/types";

const MOCK_WALLET_ID = "11111111-1111-4111-8111-111111111111";
const MOCK_DRAFT_ID = "55555555-5555-4555-8555-555555555555";
const MOCK_TX_ID = "66666666-6666-4666-8666-666666666666";
const MOCK_CORR_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

const MOCK_CONTACTS: ContactOption[] = [
  { contactId: "22222222-2222-4222-8222-222222222222", displayName: "Mẹ", maskedAccount: "•••• 1204" },
  { contactId: "22222222-2222-4222-8222-222222222223", displayName: "Minh", maskedAccount: "•••• 4507" },
  { contactId: "22222222-2222-4222-8222-222222222224", displayName: "Minh", maskedAccount: "•••• 8812" },
];

let mockBalance = 3_200_000;
let mockDraft: DraftData | null = null;
let mockReceipts: Record<string, ReceiptDto> = {};
let mockHistory: TransactionSummaryItem[] = [];

export async function mockApiDispatch<T>(
  method: "GET" | "POST" | "PATCH",
  path: string,
  body?: unknown,
  headers?: Record<string, string>
): Promise<T> {
  if (method === "POST" && path === "/api/v1/demo/sessions") {
    mockBalance = 3_200_000;
    mockDraft = null;
    mockReceipts = {};
    mockHistory = [];
    return {
      sandbox: true,
      currency: "VND",
      expiresAt: new Date(Date.now() + 7200_000).toISOString(),
      seedProfile: "STEWARD_3M2",
    } as T;
  }

  if (method === "POST" && path === "/api/v1/demo/reset") {
    mockBalance = 3_200_000;
    mockDraft = null;
    mockReceipts = {};
    mockHistory = [];
    return {
      sandbox: true,
      currency: "VND",
      expiresAt: new Date(Date.now() + 7200_000).toISOString(),
      seedProfile: "STEWARD_3M2",
    } as T;
  }

  if (method === "GET" && path === "/api/v1/wallet") {
    const data: WalletData = { walletId: MOCK_WALLET_ID, balanceVnd: mockBalance, currency: "VND" };
    return data as T;
  }

  if (method === "GET" && path.startsWith("/api/v1/contacts")) {
    return { items: MOCK_CONTACTS } as T;
  }

  if (method === "POST" && path === "/api/v1/conversations") {
    return {
      conversationId: "33333333-3333-4333-8333-333333333333",
      createdAt: new Date().toISOString(),
    } as T;
  }

  if (method === "POST" && path.endsWith("/messages")) {
    const req = body as TurnRequest;
    const lower = req.text.toLowerCase();
    if (lower.includes("minh") && !req.selectedContactId) {
      const resp: TurnResponseData = {
        conversationId: "33333333-3333-4333-8333-333333333333",
        responseId: crypto.randomUUID(),
        correlationId: MOCK_CORR_ID,
        outcome: "NEEDS_CLARIFICATION",
        answer: "Có 2 người tên Minh trong danh bạ. Vui lòng chọn đúng người nhận.",
        draftId: null,
        reasonCode: "AMBIGUOUS_PAYEE",
        contactOptions: MOCK_CONTACTS.slice(1),
      };
      return resp as T;
    }

    if (lower.includes("điện") || lower.includes("hóa đơn")) {
      const now = Date.now();
      mockDraft = {
        draftId: MOCK_DRAFT_ID,
        operation: "PAY_BILL",
        status: "AWAITING_CONFIRMATION",
        version: 1,
        confirmationPending: false,
        transactionId: null,
        correlationId: MOCK_CORR_ID,
        source: { walletId: MOCK_WALLET_ID, displayName: "Ví demo" },
        recipient: {
          type: "MERCHANT",
          id: "88888888-8888-4888-8888-888888888881",
          displayName: "EVN TP.HCM",
          maskedAccount: null,
        },
        amountVnd: 320_000,
        feeVnd: 0,
        totalVnd: 320_000,
        currency: "VND",
        note: "Thanh toán tiền điện kỳ 2026-11",
        operationDetails: {
          billId: "77777777-7777-4777-8777-777777777781",
          billVersion: 1,
          periodKey: "2026-11",
        },
        createdAt: new Date(now).toISOString(),
        expiresAt: new Date(now + 600_000).toISOString(),
      };
      return {
        conversationId: "33333333-3333-4333-8333-333333333333",
        responseId: crypto.randomUUID(),
        correlationId: MOCK_CORR_ID,
        outcome: "DRAFT_READY",
        answer: "Mình đã lấy thông tin hóa đơn điện EVN TP.HCM kỳ 2026-11. Vui lòng kiểm tra trước khi xác nhận.",
        draftId: MOCK_DRAFT_ID,
        reasonCode: null,
        contactOptions: [],
      } as T;
    }

    if (lower.includes("vé") || lower.includes("phim")) {
      const now = Date.now();
      mockDraft = {
        draftId: MOCK_DRAFT_ID,
        operation: "CINEMA_CHECKOUT",
        status: "AWAITING_CONFIRMATION",
        version: 1,
        confirmationPending: false,
        transactionId: null,
        correlationId: MOCK_CORR_ID,
        source: { walletId: MOCK_WALLET_ID, displayName: "Ví demo" },
        recipient: {
          type: "MERCHANT",
          id: "88888888-8888-4888-8888-888888888882",
          displayName: "CGV Demo",
          maskedAccount: null,
        },
        amountVnd: 180_000,
        feeVnd: 0,
        totalVnd: 180_000,
        currency: "VND",
        note: "Đặt vé xem phim CGV Demo",
        operationDetails: {
          cartId: "99999999-9999-4999-8999-999999999900",
          cartVersion: 1,
          items: [
            {
              itemId: "99999999-9999-4999-8999-999999999991",
              displayName: "Vé 2D tiêu chuẩn",
              quantity: 2,
              unitPriceVnd: 90_000,
              lineTotalVnd: 180_000,
            },
          ],
        },
        createdAt: new Date(now).toISOString(),
        expiresAt: new Date(now + 600_000).toISOString(),
      };
      return {
        conversationId: "33333333-3333-4333-8333-333333333333",
        responseId: crypto.randomUUID(),
        correlationId: MOCK_CORR_ID,
        outcome: "DRAFT_READY",
        answer: "Mình đã báo giá giỏ hàng vé xem phim tại CGV Demo. Vui lòng kiểm tra trước khi xác nhận.",
        draftId: MOCK_DRAFT_ID,
        reasonCode: null,
        contactOptions: [],
      } as T;
    }

    const recipient = req.selectedContactId
      ? MOCK_CONTACTS.find((c) => c.contactId === req.selectedContactId) ?? MOCK_CONTACTS[0]
      : MOCK_CONTACTS[0];

    const now = Date.now();
    mockDraft = {
      draftId: MOCK_DRAFT_ID,
      operation: "TRANSFER",
      status: "AWAITING_CONFIRMATION",
      version: 1,
      confirmationPending: false,
      transactionId: null,
      correlationId: MOCK_CORR_ID,
      source: { walletId: MOCK_WALLET_ID, displayName: "Ví demo" },
      recipient: {
        type: "CONTACT",
        id: recipient.contactId,
        displayName: recipient.displayName,
        maskedAccount: recipient.maskedAccount,
      },
      amountVnd: 500_000,
      feeVnd: 0,
      totalVnd: 500_000,
      currency: "VND",
      note: "Giao dịch mô phỏng M1",
      operationDetails: {},
      createdAt: new Date(now).toISOString(),
      expiresAt: new Date(now + 600_000).toISOString(),
    };

    const resp: TurnResponseData = {
      conversationId: "33333333-3333-4333-8333-333333333333",
      responseId: crypto.randomUUID(),
      correlationId: MOCK_CORR_ID,
      outcome: "DRAFT_READY",
      answer: "Mình đã chuẩn bị bản nháp. Bạn hãy kiểm tra kỹ trước khi xác nhận bằng Demo PIN.",
      draftId: MOCK_DRAFT_ID,
      reasonCode: null,
      contactOptions: [],
    };
    return resp as T;
  }

  if (method === "POST" && path === "/api/v1/voice/transcriptions") {
    return { transcript: "Chuyển cho mẹ 500 nghìn", durationMs: 4200 } as T;
  }

  if (method === "GET" && path.startsWith("/api/v1/drafts/")) {
    if (!mockDraft) {
      throw new TrustPayApiError({
        status: 404,
        code: "RESOURCE_NOT_FOUND",
        message: "Không tìm thấy bản nháp.",
      });
    }
    return mockDraft as T;
  }

  if (method === "PATCH" && path.startsWith("/api/v1/drafts/")) {
    if (!mockDraft) {
      throw new TrustPayApiError({ status: 404, code: "RESOURCE_NOT_FOUND", message: "Không tìm thấy bản nháp." });
    }
    const patch = body as {
      expectedVersion: number;
      note?: string;
      contactId?: string;
      amountVnd?: number;
      cartItems?: Array<{ itemId: string; quantity: number }>;
    };
    if (mockDraft.operation === "CINEMA_CHECKOUT" && "items" in mockDraft.operationDetails) {
      const details = mockDraft.operationDetails;
      const existingItems = details.items;
      const updatedItems = patch.cartItems
        ? existingItems
            .map((item) => {
              const found = patch.cartItems?.find((c) => c.itemId === item.itemId);
              if (!found) return null;
              return {
                ...item,
                quantity: found.quantity,
                lineTotalVnd: found.quantity * item.unitPriceVnd,
              };
            })
            .filter((item): item is NonNullable<typeof item> => item !== null)
        : existingItems;
      const recalculatedTotal = updatedItems.reduce((acc, item) => acc + item.lineTotalVnd, 0);
      mockDraft = {
        ...mockDraft,
        version: patch.expectedVersion + 1,
        note: patch.note ?? mockDraft.note,
        amountVnd: recalculatedTotal,
        totalVnd: recalculatedTotal,
        operationDetails: {
          cartId: details.cartId,
          cartVersion: details.cartVersion + 1,
          items: updatedItems,
        },
      };
      return mockDraft as T;
    }
    const nextContact = patch.contactId
      ? MOCK_CONTACTS.find((c) => c.contactId === patch.contactId) ?? null
      : null;
    if (patch.contactId && !nextContact) {
      throw new TrustPayApiError({ status: 404, code: "RESOURCE_NOT_FOUND", message: "Không tìm thấy người nhận." });
    }
    const nextAmount = patch.amountVnd ?? mockDraft.amountVnd;
    mockDraft = {
      ...mockDraft,
      version: patch.expectedVersion + 1,
      note: patch.note ?? mockDraft.note,
      recipient: nextContact
        ? {
            type: "CONTACT",
            id: nextContact.contactId,
            displayName: nextContact.displayName,
            maskedAccount: nextContact.maskedAccount,
          }
        : mockDraft.recipient,
      amountVnd: nextAmount,
      totalVnd: nextAmount,
    };
    return mockDraft as T;
  }

  if (method === "POST" && path.endsWith("/cancel")) {
    if (!mockDraft) {
      throw new TrustPayApiError({ status: 404, code: "RESOURCE_NOT_FOUND", message: "Không tìm thấy bản nháp." });
    }
    mockDraft = { ...mockDraft, status: "CANCELLED" };
    return { draftId: mockDraft.draftId, version: mockDraft.version, status: "CANCELLED" } as T;
  }

  if (method === "POST" && path.endsWith("/confirm")) {
    if (!mockDraft) {
      throw new TrustPayApiError({ status: 404, code: "RESOURCE_NOT_FOUND", message: "Không tìm thấy bản nháp." });
    }
    const req = body as { expectedVersion: number; demoPin: string };
    if (!headers?.["Idempotency-Key"]) {
      throw new TrustPayApiError({ status: 400, code: "INVALID_REQUEST", message: "Thiếu Idempotency-Key." });
    }
    if (req.demoPin !== "246810") {
      throw new TrustPayApiError({ status: 403, code: "DEMO_PIN_INVALID", message: "Mã PIN demo chưa đúng." });
    }
    mockBalance -= mockDraft.totalVnd;
    const committedAt = new Date().toISOString();
    const receipt: ReceiptDto = {
      transactionId: MOCK_TX_ID,
      operation: mockDraft.operation,
      status: "SUCCEEDED",
      draftId: mockDraft.draftId,
      draftVersion: req.expectedVersion,
      correlationId: mockDraft.correlationId,
      committedAt,
      source: mockDraft.source,
      recipient: mockDraft.recipient,
      amountVnd: mockDraft.amountVnd,
      feeVnd: 0,
      totalVnd: mockDraft.totalVnd,
      currency: "VND",
      note: mockDraft.note,
      operationDetails: mockDraft.operationDetails,
    };
    mockReceipts[MOCK_TX_ID] = receipt;
    mockHistory = [
      {
        transactionId: MOCK_TX_ID,
        draftId: mockDraft.draftId,
        operation: mockDraft.operation,
        status: "SUCCEEDED",
        recipientDisplayName: mockDraft.recipient.displayName,
        totalVnd: mockDraft.totalVnd,
        currency: "VND",
        committedAt,
      },
      ...mockHistory,
    ];
    mockDraft = { ...mockDraft, status: "SUCCEEDED", transactionId: MOCK_TX_ID };
    const result: ConfirmationResult = {
      operation: mockDraft.operation,
      draftId: mockDraft.draftId,
      draftVersion: req.expectedVersion,
      status: "SUCCEEDED",
      transactionId: MOCK_TX_ID,
      reasonCode: null,
      receipt,
    };
    return result as T;
  }

  if (method === "GET" && path.startsWith("/api/v1/confirmations/status")) {
    throw new TrustPayApiError({
      status: 404,
      code: "CONFIRMATION_NOT_FOUND",
      message: "Chưa tìm thấy bản ghi xác nhận.",
    });
  }

  if (method === "GET" && path.startsWith("/api/v1/transactions/")) {
    const id = path.split("/").pop() ?? "";
    const receipt = mockReceipts[id];
    if (!receipt) {
      throw new TrustPayApiError({ status: 404, code: "RESOURCE_NOT_FOUND", message: "Không tìm thấy giao dịch." });
    }
    return { transactionId: id, status: "SUCCEEDED", receipt } as T;
  }

  if (method === "GET" && path.startsWith("/api/v1/transactions")) {
    return {
      items: mockHistory,
      page: { limit: 20, hasMore: false, nextCursor: null },
    } as T;
  }

  if (method === "GET" && path.startsWith("/api/v1/security/events")) {
    const items: SecurityEventItem[] = mockHistory.length
      ? [
          {
            eventId: "77777777-7777-4777-8777-777777777777",
            correlationId: MOCK_CORR_ID,
            source: "AGENT_SHIELD",
            action: "POLICY_EVALUATED",
            decision: "ALLOW",
            reasonCode: "ALLOWED",
            confirmationStatus: "SUCCEEDED",
            policyVersion: "p0-v1",
            transactionId: MOCK_TX_ID,
            createdAt: new Date().toISOString(),
          },
        ]
      : [];
    return { items, page: { limit: 20, hasMore: false, nextCursor: null } } as T;
  }

  throw new TrustPayApiError({
    status: 404,
    code: "RESOURCE_NOT_FOUND",
    message: "Không tìm thấy endpoint mock.",
  });
}
