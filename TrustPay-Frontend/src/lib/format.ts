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
      return "Chuyển tiền";
    case "PAY_BILL":
      return "Thanh toán hóa đơn điện";
    case "CINEMA_CHECKOUT":
      return "Đặt vé xem phim";
  }
}

const VN_DAY_FORMATTER = new Intl.DateTimeFormat("vi-VN", {
  timeZone: "Asia/Ho_Chi_Minh",
  weekday: "long",
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
});

const VN_TIME_FORMATTER = new Intl.DateTimeFormat("vi-VN", {
  timeZone: "Asia/Ho_Chi_Minh",
  hourCycle: "h23",
  hour: "2-digit",
  minute: "2-digit",
});

export function formatVnDay(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "Chưa rõ ngày" : VN_DAY_FORMATTER.format(date);
}

export function formatVnTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "—" : VN_TIME_FORMATTER.format(date);
}
