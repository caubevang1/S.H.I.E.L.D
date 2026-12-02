import type { ConfirmationResult } from "@/lib/api/types";

export class ShieldApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly retryAfter: number | null;
  readonly confirmation?: ConfirmationResult;
  readonly isNetworkOrTimeout: boolean;

  constructor(params: {
    status: number;
    code: string;
    message: string;
    requestId?: string | null;
    retryAfter?: number | null;
    confirmation?: ConfirmationResult;
    isNetworkOrTimeout?: boolean;
  }) {
    super(params.message);
    this.name = "ShieldApiError";
    this.status = params.status;
    this.code = params.code;
    this.requestId = params.requestId ?? null;
    this.retryAfter = params.retryAfter ?? null;
    this.confirmation = params.confirmation;
    this.isNetworkOrTimeout = params.isNetworkOrTimeout ?? false;
  }
}

const REASON_MESSAGES_VI: Record<string, string> = {
  AUTH_REQUIRED: "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.",
  CSRF_REJECTED: "Yêu cầu không hợp lệ về nguồn gốc truy cập.",
  DEMO_PIN_INVALID: "Mã PIN chưa đúng. Vui lòng kiểm tra và nhập lại.",
  PIN_RATE_LIMITED: "Bạn đã nhập sai PIN quá số lần cho phép. Vui lòng đợi trước khi thử lại.",
  SNAPSHOT_CHANGED: "Thông tin bản nháp hoặc giỏ hàng đã thay đổi. Vui lòng kiểm tra và xác nhận lại.",
  DRAFT_EXPIRED: "Bản nháp đã hết hiệu lực (10 phút). Hãy tạo yêu cầu mới nếu cần.",
  DRAFT_CANCELLED: "Bản nháp này đã được hủy trước khi thực thi.",
  CONFIRMATION_CANCELLED: "Yêu cầu xác nhận đã bị hủy trước khi ghi sổ.",
  DRAFT_ALREADY_SUCCEEDED: "Bản nháp này đã hoàn tất giao dịch. Đang tải biên nhận.",
  DRAFT_CONFIRMATION_PENDING: "Bản nháp đang có một lần xác nhận chờ xác minh. Không thể gửi lần khác.",
  IDEMPOTENCY_CONFLICT: "Khóa xác nhận bị xung đột với tham số khác. Không thực hiện ghi nợ.",
  MANDATE_EXPIRED: "Ủy quyền xác nhận đã quá 120 giây. Vui lòng duyệt lại bản nháp.",
  MANDATE_CONSUMED: "Ủy quyền này đã được sử dụng hoặc thu hồi.",
  MANDATE_INVALID: "Ủy quyền giao dịch không hợp lệ hoặc đã bị thu hồi.",
  PAYEE_NOT_ALLOWED: "Người nhận không hợp lệ hoặc không thuộc phiên hiện tại.",
  EXECUTION_LIMIT: "Giao dịch vượt quá giới hạn thực thi cho phép.",
  INSUFFICIENT_FUNDS: "Ví mô phỏng không đủ số dư. Không ghi nợ.",
  OVER_LIMIT: "Hạn mức tối đa là 5.000.000 đ mỗi giao dịch.",
  STANDING_MANDATE_INVALID: "Ủy quyền tự trả hóa đơn không hợp lệ.",
  STANDING_MANDATE_SCOPE_MISMATCH: "Giao dịch nằm ngoài phạm vi ủy quyền tự trả.",
  STANDING_MANDATE_REVOKED: "Ủy quyền tự trả hóa đơn đã bị thu hồi.",
  STANDING_MANDATE_EXPIRED: "Ủy quyền tự trả hóa đơn đã hết hạn.",
  STANDING_MANDATE_LIMIT_EXCEEDED: "Hóa đơn vượt hạn mức ủy quyền tự trả.",
  MERCHANT_UNVERIFIED: "Đơn vị thụ hưởng chưa được xác minh trong hệ thống.",
  BILL_ALREADY_PAID: "Hóa đơn kỳ này đã được thanh toán trước đó.",
  CART_ALREADY_CHECKED_OUT: "Giỏ hàng này đã được thanh toán trước đó.",
  SPEECH_SOURCE_STALE: "Bản nháp gắn với phản hồi này đã thay đổi hoặc không còn hiệu lực để đọc.",
  CONFIRMATION_OUTCOME_UNAVAILABLE: "Chưa xác minh được kết quả xác nhận từ máy chủ. Hệ thống đang tra cứu lại.",
  CONFIRMATION_NOT_FOUND: "Chưa tìm thấy bản ghi xác nhận. Không mặc định thất bại — hãy kiểm tra lại.",
  TRANSACTION_ROLLED_BACK: "Giao dịch đã được máy chủ xác minh hoàn tác an toàn. Chưa ghi nợ.",
  SECURITY_CHECK_UNAVAILABLE: "Kiểm soát an toàn AgentShield chưa khả dụng, từ chối ghi sổ để bảo vệ ví.",
  API_UNAVAILABLE: "Tính năng xác nhận đang tạm khóa hoặc máy chủ tạm thời chưa khả dụng.",
  BUSINESS_VALIDATION_FAILED: "Dữ liệu yêu cầu chưa hợp lệ theo quy tắc nghiệp vụ.",
  RESOURCE_NOT_FOUND: "Không tìm thấy tài nguyên trong phiên hiện tại.",
  UNTRUSTED_CONTEXT: "Phát hiện nội dung bên ngoài không đáng tin cậy. Yêu cầu bị từ chối an toàn.",
  POLICY_DENIED: "AgentShield từ chối yêu cầu theo chính sách bảo mật.",
  TRIAL_ACCOUNT_LOCKED: "Tài khoản dùng thử dùng chung nên không đổi được mật khẩu hoặc mã PIN.",
};

export function mapReasonToVietnamese(code: string | null | undefined, fallback?: string): string {
  if (!code) {
    return fallback ?? "Đã có lỗi xảy ra.";
  }
  return REASON_MESSAGES_VI[code] ?? fallback ?? `Yêu cầu bị từ chối (${code}).`;
}
