import { expect, test } from "@playwright/test";

test.describe("M2 Protected Transfer E2E (Live API + Mock Provider)", () => {
  test("E2E-01: Start demo session, verify 10M balance, and reset revokes old session", async ({
    page,
    context,
    request,
  }) => {
    await page.goto("/");
    await page.getByTestId("start-demo-btn").click();

    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.getByTestId("dashboard-wallet-balance")).toContainText(/10\.000\.000/);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/10\.000\.000/);

    const oldWallet = await page.evaluate(async () => {
      const res = await fetch("/api/v1/wallet", { credentials: "same-origin" });
      return (await res.json()) as { data: { walletId: string; balanceVnd: number } };
    });
    expect(oldWallet.data.balanceVnd).toBe(10_000_000);

    const cookiesBefore = await context.cookies();
    const oldSessionCookie = cookiesBefore.find((c) => c.name === "__Host-trustpay_sid");
    expect(oldSessionCookie?.value).toBeTruthy();

    const resetResponsePromise = page.waitForResponse(
      (res) => res.url().includes("/api/v1/demo/reset") && res.request().method() === "POST"
    );
    await page.getByTestId("reset-session-btn").click();
    const resetRes = await resetResponsePromise;
    expect(resetRes.status()).toBe(200);

    await expect(page.getByTestId("dashboard-wallet-balance")).toContainText(/10\.000\.000/);
    const newWallet = await page.evaluate(async () => {
      const res = await fetch("/api/v1/wallet", { credentials: "same-origin" });
      return (await res.json()) as { data: { walletId: string; balanceVnd: number } };
    });
    expect(newWallet.data.balanceVnd).toBe(10_000_000);
    expect(newWallet.data.walletId).not.toBe(oldWallet.data.walletId);

    // Old revoked cookie must fail with 401 AUTH_REQUIRED
    const staleRes = await request.get("http://localhost:3000/api/v1/wallet", {
      headers: {
        Cookie: `__Host-trustpay_sid=${oldSessionCookie!.value}`,
      },
    });
    expect(staleRes.status()).toBe(401);
    const staleJson = (await staleRes.json()) as { error: { code: string } };
    expect(staleJson.error.code).toBe("AUTH_REQUIRED");
  });

  test("E2E-02: Vietnamese transfer with disambiguation, zero optimistic debit, PIN confirm, and receipt", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("start-demo-btn").click();
    await expect(page).toHaveURL(/\/dashboard$/);

    await page.getByRole("link", { name: "Trợ lý AI" }).click();
    await expect(page).toHaveURL(/\/assistant$/);

    await page.getByTestId("chat-input").fill("Chuyển cho Minh 200 nghìn");
    await page.getByTestId("chat-send-btn").click();

    const contactButtons = page.getByTestId("contact-option-btn");
    await expect(contactButtons).toHaveCount(2);
    await contactButtons.first().click();

    const draftCard = page.getByTestId("trusted-draft-card");
    await expect(draftCard).toContainText(/200\.000/);
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");

    // Zero optimistic debit before explicit confirm
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/10\.000\.000/);

    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();

    const receiptCard = page.getByTestId("receipt-card");
    await expect(receiptCard).toBeVisible();
    await expect(receiptCard).toContainText("SUCCEEDED");
    await expect(receiptCard).toContainText(/200\.000/);

    // Sidebar balance drops to 9,800,000 VND only after commit
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.800\.000/);

    await page.getByRole("link", { name: "Giao dịch" }).click();
    await expect(page).toHaveURL(/\/transactions$/);
    await expect(page.getByRole("main").getByText("Minh")).toBeVisible();
    await expect(page.getByRole("main").getByText(/200\.000/)).toBeVisible();

    await page.getByRole("link", { name: "AgentShield" }).click();
    await expect(page).toHaveURL(/\/security$/);
    await expect(page.getByRole("main").getByText("LEDGER_COMMITTED")).toBeVisible();
  });
});
