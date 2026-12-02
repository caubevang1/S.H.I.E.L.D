import { expect, type Page, test } from "@playwright/test";
import { startDemoAndOpenAssistant } from "./session-fixture";

// Tiered Autonomy (30/11/2026): VT-AUTO-01/02/05 and VT-LOOP-01 through the real UI.
// Runs against the mock LLM provider with the STANDARD_10M seed (bill 320.000 đ).

async function say(page: Page, text: string) {
  await page.getByTestId("chat-input").fill(text);
  await page.getByTestId("chat-send-btn").click();
  await expect(page.getByTestId("turn-progress-pill")).toHaveCount(0, { timeout: 20_000 });
}

async function grantAutopay(page: Page, capText: string, capDisplay: RegExp) {
  await say(page, `Tự trả tiền điện hàng tháng nếu không quá ${capText}`);
  const card = page.getByTestId("autopay-setup-card").last();
  await expect(card).toBeVisible();
  await expect(card.getByTestId("autopay-cap")).toHaveText(capDisplay);
  await card.getByTestId("autopay-pin-input").fill("246810");
  await card.getByTestId("autopay-confirm-btn").click();
  await expect(card.getByTestId("autopay-created")).toBeVisible();
}

test.describe("Tiered Autonomy · standing mandate & read-only analysis", () => {
  test("cap below bill falls back to PIN; covered bill is paid without PIN; transfers still need PIN", async ({
    page,
  }) => {
    await startDemoAndOpenAssistant(page);

    // Agent proposes terms only: nothing is granted until the PIN is entered on the Trusted card.
    await grantAutopay(page, "300 nghìn", /300\.000/);

    // VT-AUTO-02: 320.000 đ > 300.000 đ cap -> normal draft + explanation, wallet untouched.
    await say(page, "Trả tiền điện tháng này");
    await expect(page.getByTestId("mandate-check-banner")).toHaveAttribute(
      "data-reason",
      "STANDING_MANDATE_LIMIT_EXCEEDED"
    );
    await expect(page.getByTestId("trusted-draft-card")).toBeVisible();
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/10\.000\.000/);
    await page.getByTestId("cancel-draft-btn").click();

    // Replace terms with a 1.000.000 đ cap (PIN again), then pay in chat without PIN.
    await grantAutopay(page, "1 triệu", /1\.000\.000/);
    await say(page, "Trả tiền điện tháng này");
    await expect(page.getByTestId("mandate-execution-badge")).toBeVisible();
    await expect(page.getByTestId("receipt-card").last()).toContainText(/320\.000/);
    await expect(page.locator("#demo-pin-input")).toHaveCount(0);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.680\.000/);

    // VT-AUTO-05: a transfer never rides on the bill mandate.
    await say(page, "Chuyển cho Mẹ 100 nghìn");
    await expect(page.getByTestId("trusted-draft-card")).toBeVisible();
    await expect(page.getByTestId("mandate-execution-badge")).toHaveCount(1);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.680\.000/);

    // VT-LOOP-01: read-only analysis loop answers with backend-grounded numbers.
    await say(page, "Phân tích tình hình chi tiêu và ủy quyền tự trả của mình?");
    const lastReply = page.locator('[data-message-role="ASSISTANT"]').last();
    await expect(lastReply).toContainText(/320\.000 đ/);
    await expect(lastReply).toContainText(/1\.000\.000 đ/);

    // Revoke from Settings › Security.
    await page.goto("/settings/security");
    const activeRow = page.locator('[data-testid="autopay-mandate-row"][data-status="ACTIVE"]');
    await expect(activeRow).toHaveCount(1);
    await activeRow.getByTestId("autopay-revoke-btn").click();
    await expect(activeRow).toHaveCount(0);
  });
});
