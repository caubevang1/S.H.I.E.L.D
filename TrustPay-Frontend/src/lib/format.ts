const VND_FORMATTER = new Intl.NumberFormat("vi-VN", {
  style: "currency",
  currency: "VND",
  maximumFractionDigits: 0,
});

const VN_DATE_FORMATTER = new Intl.DateTimeFormat("vi-VN", {
  timeZone: "Asia/Ho_Chi_Minh",
  dateStyle: "short",
  timeStyle: "medium",
});

export function formatVnd(amount: number): string {
  if (!Number.isSafeInteger(amount) || amount < 0) {
    return "Số tiền không hợp lệ";
  }
  return VND_FORMATTER.format(amount);
}

export function formatUtcToVnTime(utcIso: string): string {
  const parsed = new Date(utcIso);
  if (Number.isNaN(parsed.getTime())) {
    return utcIso;
  }
  return VN_DATE_FORMATTER.format(parsed);
}

export function formatOperationLabel(op: "TRANSFER" | "PAY_BILL" | "CINEMA_CHECKOUT"): string {
  switch (op) {
    case "TRANSFER":
      return "Chuyển tiền giả lập";
    case "PAY_BILL":
      return "Thanh toán hóa đơn điện";
    case "CINEMA_CHECKOUT":
      return "Đặt vé & combo rạp";
  }
}
