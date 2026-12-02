import { randomUUID } from "node:crypto";
import { expect, type Page, test } from "@playwright/test";

const password = "shield-test-only";
const paymentPin = "135790";

async function register(page: Page, displayName: string, email: string) {
  await page.goto("/register");
  await page.getByLabel("Tên hiển thị").fill(displayName);
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel(/Mật khẩu/).fill(password);
  await page.getByLabel(/Mã PIN thanh toán/).fill(paymentPin);
  await page.getByRole("button", { name: "Đăng ký", exact: true }).click();
  await expect(page.getByTestId("dashboard-wallet-balance")).toContainText("5.000.000");
}

test("Accounts can clarify a transfer, confirm it with their PIN, and see persistent activity", async ({
  browser,
  page,
  baseURL,
}) => {
  const suffix = randomUUID();
  const senderEmail = `sender-${suffix}@example.test`;
  const recipientEmail = `recipient-${suffix}@example.test`;
  const recipientContext = await browser.newContext({ baseURL });
  try {
    const recipient = await recipientContext.newPage();
    await page.goto("/assistant");
    await expect(page).toHaveURL(/\/login$/);
    await register(page, "Người Gửi", senderEmail);
    await register(recipient, "Người Nhận", recipientEmail);

    await page.getByRole("link", { name: "Cài đặt" }).click();
    await page.getByRole("button", { name: "Thêm người nhận" }).click();
    await page.getByLabel("Tên gợi nhớ").fill("Lan P2P");
    await page.getByLabel("Email người nhận").fill(recipientEmail);
    await page.getByRole("button", { name: "Thêm vào danh bạ" }).click();
    await expect(page.getByRole("listitem").filter({ hasText: "Lan P2P" })).toContainText("Đã liên kết ví S.H.I.E.L.D");

    await page.getByRole("link", { name: "Trang chủ" }).click();
    await page.getByRole("textbox", { name: "Yêu cầu của bạn" }).fill("Chuyển cho Lan P2P");
    await page.getByRole("button", { name: "Gửi yêu cầu" }).click();
    await expect(page).toHaveURL(/\/assistant\?entry=[a-f0-9-]+$/);
    await expect(page.getByTestId("judge-mission-bar")).toHaveCount(0);
    await expect(page.getByRole("log")).toContainText(/bao nhiêu/i);
    const composer = page.getByRole("textbox", { name: "Yêu cầu của bạn" });
    await expect(page.getByTestId("trusted-draft-card")).toHaveCount(0);
    await composer.fill("500 nghìn");
    await composer.press("Enter");
    const reply = page.getByRole("log").locator('[data-message-role="ASSISTANT"]').last();
    await expect(reply.getByTestId("trusted-draft-card")).toContainText("Lan P2P");
    await expect(page.getByTestId("draft-total-vnd")).toContainText("500.000");
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText("5.000.000");
    await page.getByTestId("open-pin-dialog-btn").click();
    await page.getByLabel("Mã PIN (6 chữ số)").fill(paymentPin);
    await page.getByTestId("confirm-pin-submit-btn").click();
    await expect(reply.getByTestId("receipt-card")).toContainText("Hoàn tất");
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText("4.500.000");

    await recipient.getByRole("link", { name: "Giao dịch" }).click();
    const incoming = recipient.getByRole("listitem").filter({ hasText: "Tiền vào" });
    await expect(incoming).toContainText("Người Gửi");
    await expect(incoming).toContainText("+500.000");
    await recipient.getByRole("link", { name: "Trang chủ" }).click();
    await expect(recipient.getByTestId("dashboard-wallet-balance")).toContainText("5.500.000");

    await page.getByRole("link", { name: "Cài đặt" }).click();
    await page.getByRole("button", { name: "Đăng xuất", exact: true }).click();
    await expect(page).toHaveURL(/\/login$/);
    await page.getByLabel("Email", { exact: true }).fill(senderEmail);
    await page.getByLabel("Mật khẩu", { exact: true }).fill("wrong-password");
    await page.getByRole("button", { name: "Đăng nhập", exact: true }).click();
    await expect(page.getByRole("alert")).toBeVisible();
    await page.getByLabel("Mật khẩu", { exact: true }).fill(password);
    await page.getByRole("button", { name: "Đăng nhập", exact: true }).click();
    await expect(page.getByTestId("dashboard-wallet-balance")).toContainText("4.500.000");
    await expect(page.getByRole("listitem").filter({ hasText: "Lan P2P" })).toContainText("500.000");

    await page.getByRole("button", { name: "Nạp tiền mô phỏng" }).click();
    await page.getByLabel("Số tiền (VND)").fill("1000000");
    await page.getByRole("button", { name: "Nạp vào ví" }).click();
    await expect(page.getByTestId("dashboard-wallet-balance")).toContainText("5.500.000");
    await expect(page.getByRole("listitem").filter({ hasText: "Nạp tiền mô phỏng" })).toContainText("+1.000.000");
  } finally {
    await recipientContext.close();
  }
});
