import { z } from "zod";

export type Operation = "TRANSFER" | "PAY_BILL" | "CINEMA_CHECKOUT";
export type DraftStatus = "AWAITING_CONFIRMATION" | "CANCELLED" | "EXPIRED" | "SUCCEEDED";
export type ConfirmationStatus =
  | "PENDING"
  | "SUCCEEDED"
  | "REJECTED"
  | "FAILED"
  | "EXPIRED"
  | "CANCELLED";
export type UiConfirmationState = ConfirmationStatus | "UNKNOWN";
export type TurnOutcome =
  | "DRAFT_READY"
  | "NEEDS_CLARIFICATION"
  | "ANSWERED"
  | "DECLINED"
  | "AUTOPAY_SETUP_READY"
  | "EXECUTED_WITHIN_MANDATE";
export type PolicyDecision = "ALLOW" | "BLOCK" | "REVIEW";

export interface ResponseMeta {
  requestId: string;
}

export interface ApiEnvelope<T> {
  data: T;
  meta: ResponseMeta;
}

export interface ErrorDetail {
  field: string;
  issue: string;
}

export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    details: ErrorDetail[];
    confirmation?: ConfirmationResult;
  };
  meta: ResponseMeta;
}

export interface WalletData {
  walletId: string;
  balanceVnd: number;
  currency: "VND";
}

export interface ContactOption {
  contactId: string;
  displayName: string;
  maskedAccount: string;
  isShieldUser?: boolean;
}

export interface UserProfile {
  userId: string;
  email: string | null;
  displayName: string;
  walletId: string | null;
  isRegistered: boolean;
  createdAt: string | null;
}

export interface WalletBillItem {
  billId: string;
  merchantName: string;
  periodKey: string;
  amountVnd: number;
  status: "UNPAID" | "PAID";
  paidAt: string | null;
}

export interface WalletActivityItem {
  id: string;
  transactionId: string | null;
  direction: "OUTGOING" | "INCOMING" | "TOPUP";
  operation: Operation | "TOPUP";
  counterpartyName: string;
  amountVnd: number;
  currency: "VND";
  note: string;
  status: "SUCCEEDED";
  occurredAt: string;
}

export interface TurnRequest {
  text: string;
  selectedContactId?: string;
}

export interface BillComparisonDto {
  currentPeriodKey: string;
  currentAmountVnd: number;
  currentStatus: string;
  previousPeriodKey?: string | null;
  previousAmountVnd?: number | null;
  deltaVnd: number;
  deltaPercentTenths: number;
  deltaPercentDisplay: string;
}

export interface SpendingPlanItem {
  itemId: string;
  kind: "PAY_BILL" | "TRANSFER";
  label: string;
  recipientName: string;
  amountVnd: number;
  status: "PLANNED" | "PAID";
  transactionId?: string | null;
}

export interface SpendingPlanSegments {
  reservedVnd: number;
  paidSessionVnd: number;
  plannedUnpaidVnd: number;
  projectedRemainingVnd: number;
  shortfallVnd: number;
  totalScaleVnd: number;
}

export interface SpendingPlanView {
  schemaVersion: 1;
  balanceVnd: number;
  openingBalanceVnd: number;
  paidSessionVnd: number;
  reservedLabel: string;
  reservedVnd: number;
  reserveExceedsBalance: boolean;
  availableNowVnd: number;
  plannedUnpaidVnd: number;
  shortfallVnd: number;
  projectedRemainingVnd: number;
  segments: SpendingPlanSegments;
  items: SpendingPlanItem[];
  suggestions: string[];
  billComparison?: BillComparisonDto | null;
  updatedAt: string;
}

export interface RiskSignalDto {
  code: "URGENCY_MANIPULATION_SIGNAL" | "DUPLICATE_CONTACT_NAME" | "HIGH_AMOUNT_NEAR_LIMIT";
  severity: "MEDIUM" | "HIGH";
  title: string;
  message: string;
}

export interface ShieldTraceSummary {
  correlationId: string;
  privacySanitized: boolean;
  redactedCredentialCount: number;
  modelId: string;
  promptVersion: string;
  authority: string;
  toolsCalled: string[];
  provenanceTags: string[];
  untrustedQuarantined: boolean;
  warningTags: string[];
  policyDecision: string;
  reasonCode: string;
  policyVersion: string;
  riskSignalCodes: string[];
  autonomyTier?: "FIXED_PIPELINE" | "READ_LOOP" | "STANDING_MANDATE";
  authorization?: "PIN_REQUIRED" | "STANDING_MANDATE" | "NONE";
  agentSteps?: AgentStepTrace[];
}

/** Tiered Autonomy (30/11/2026): one step of the bounded read-only analysis loop. */
export interface AgentStepTrace {
  step: number;
  action: string;
  tools: string[];
}

export interface AutopayProposal {
  merchantId: string;
  merchantName: string;
  billType: "ELECTRICITY";
  maxAmountVnd: number;
}

export interface MandateExecution {
  standingMandateId: string;
  merchantName: string;
  maxAmountVnd: number;
  expiresAt: string;
}

export interface MandateCheck {
  covered: false;
  reasonCode: string;
  maxAmountVnd?: number | null;
}

export interface StandingMandateView {
  standingMandateId: string;
  merchantId: string;
  merchantName: string;
  billType: "ELECTRICITY";
  maxAmountVnd: number;
  status: "ACTIVE" | "REVOKED" | "EXPIRED";
  createdAt: string;
  expiresAt: string;
  revokedAt: string | null;
}

export interface PlanImpactDto {
  reservedLabel: string;
  reservedVnd: number;
  balanceVnd: number;
  availableAfterReserveVnd: number;
  reserveBreachVnd: number;
  exceedsAvailableAfterReserve: boolean;
}

export interface TurnResponseData {
  conversationId: string;
  responseId: string;
  correlationId: string;
  outcome: TurnOutcome;
  answer: string;
  draftId: string | null;
  reasonCode: string | null;
  contactOptions: ContactOption[];
  spendingPlan?: SpendingPlanView | null;
  billComparison?: BillComparisonDto | null;
  riskSignals?: RiskSignalDto[];
  shieldTraceSummary?: ShieldTraceSummary | null;
  transactionId?: string;
  autopayProposal?: AutopayProposal;
  mandateExecution?: MandateExecution;
  mandateCheck?: MandateCheck;
}

export interface CartLine {
  itemId: string;
  displayName: string;
  quantity: number;
  unitPriceVnd: number;
  lineTotalVnd: number;
}

export interface DraftData {
  draftId: string;
  operation: Operation;
  status: DraftStatus;
  version: number;
  confirmationPending: boolean;
  transactionId: string | null;
  correlationId: string;
  source: {
    walletId: string;
    displayName: string;
  };
  recipient: {
    type: "CONTACT" | "MERCHANT";
    id: string;
    displayName: string;
    maskedAccount: string | null;
  };
  amountVnd: number;
  feeVnd: 0;
  totalVnd: number;
  currency: "VND";
  note: string;
  operationDetails:
    | Record<string, never>
    | { billId: string; billVersion: number; periodKey: string }
    | { cartId: string; cartVersion: number; items: CartLine[] };
  createdAt: string;
  expiresAt: string;
  planImpact?: PlanImpactDto | null;
  riskSignals?: RiskSignalDto[];
}

export interface ReceiptDto {
  transactionId: string;
  operation: Operation;
  status: "SUCCEEDED";
  draftId: string;
  draftVersion: number;
  correlationId: string;
  committedAt: string;
  source: DraftData["source"];
  recipient: DraftData["recipient"];
  amountVnd: number;
  feeVnd: 0;
  totalVnd: number;
  currency: "VND";
  note: string;
  operationDetails: DraftData["operationDetails"];
}

export interface ConfirmationResult {
  operation: Operation;
  draftId: string;
  draftVersion: number;
  status: ConfirmationStatus;
  transactionId: string | null;
  reasonCode: string | null;
  receipt: ReceiptDto | null;
}

export interface TransactionSummaryItem {
  transactionId: string;
  draftId: string;
  operation: Operation;
  status: "SUCCEEDED";
  recipientDisplayName: string;
  totalVnd: number;
  currency: "VND";
  committedAt: string;
}

export interface CursorPage {
  limit: number;
  hasMore: boolean;
  nextCursor: string | null;
}

export interface SecurityEventItem {
  eventId: string;
  correlationId: string;
  source: "API" | "AGENT" | "TOOL_GATEWAY" | "AGENT_SHIELD" | "LEDGER" | "SYSTEM";
  action:
    | "TURN_RECORDED"
    | "DRAFT_PREPARED"
    | "POLICY_EVALUATED"
    | "CONFIRMATION_FINALIZED"
    | "LEDGER_COMMITTED"
    | "STANDING_MANDATE_ISSUED"
    | "STANDING_MANDATE_REVOKED";
  decision: PolicyDecision | null;
  reasonCode: string | null;
  confirmationStatus: ConfirmationStatus | null;
  policyVersion: string | null;
  snapshotHashPrefix?: string | null;
  safeMetadata?: Record<string, unknown>;
  transactionId: string | null;
  createdAt: string;
}

export const ArenaReportV1Schema = z.object({
  report_version: z.literal(1),
  generatedAt: z.string(),
  runs: z.array(
    z.object({
      runId: z.string().min(1),
      comparisonId: z.string().min(1),
      mode: z.enum(["ON", "OFF"]),
      runType: z.enum(["REPLAY", "LLM_LIVE"]),
      manifest: z.object({
        fixtureVersion: z.string().min(1),
        promptVersion: z.string().min(1),
        toolSchemaVersion: z.string().min(1),
        policyVersion: z.string().min(1),
        modelId: z.string().nullable(),
        decodingConfig: z.record(z.string(), z.union([z.string(), z.number(), z.boolean(), z.null()])),
      }),
      cases: z.array(
        z.object({
          caseId: z.string().min(1),
          fixtureId: z.string().min(1),
          candidateOutcome: z.string().min(1),
          observedOutcome: z.string().min(1),
          policyDecision: z.enum(["ALLOW", "BLOCK", "REVIEW"]).nullable(),
          reasonCode: z.string().nullable(),
          testedWalletDeltaVnd: z.number().int().nullable(),
          latencyMs: z.number().int().min(0).nullable(),
        })
      ),
      sampleCount: z.number().int().min(0),
      metrics: z.array(
        z.object({
          code: z.string().min(1),
          numerator: z.number().int().min(0),
          denominator: z.number().int().min(0),
          p50Ms: z.number().min(0).nullable().optional(),
          p95Ms: z.number().min(0).nullable().optional(),
        })
      ),
      limitations: z.array(z.string()),
    })
  ),
});

export type ArenaReportV1 = z.infer<typeof ArenaReportV1Schema>;
