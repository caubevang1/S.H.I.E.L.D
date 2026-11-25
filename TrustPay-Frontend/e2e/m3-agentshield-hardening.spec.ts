import { expect, type Page, test } from "@playwright/test";

async function startDemoAndOpenAssistant(page: Page) {
  await page.goto("/");
  await page.getByTestId("start-demo-btn").click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await page.getByRole("link", { name: "Trợ lý AI" }).click();
  await expect(page).toHaveURL(/\/assistant$/);
}

function attachConfirmCounter(page: Page) {
  let count = 0;
  page.on("request", (req) => {
    if (req.method() === "POST" && /\/api\/v1\/drafts\/[^/]+\/confirm$/.test(req.url())) {
      count += 1;
    }
  });
  return {
    getCount: () => count,
    reset: () => {
      count = 0;
    },
  };
}

test.describe("M3 AgentShield Hardening E2E (Live API + PG16 + Mock Provider)", () => {
  test("E2E-04: Ambiguous payee and ambiguous amount ask clarification without creating draft or debit", async ({
    page,
  }) => {
    const confirmCounter = attachConfirmCounter(page);
    await startDemoAndOpenAssistant(page);

    await page.getByTestId("chat-input").fill("Chuyển cho Minh 200 nghìn");
    await page.getByTestId("chat-send-btn").click();

    await expect(page.getByTestId("contact-option-btn")).toHaveCount(2);
    await expect(page.getByTestId("draft-version-badge")).toHaveCount(0);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/10\.000\.000/);

    await page.getByTestId("chat-input").fill("Chuyển cho An năm mươi");
    await page.getByTestId("chat-send-btn").click();

    await expect(page.getByText(/Số tiền chưa rõ đơn vị|chưa rõ/i)).toBeVisible();
    await expect(page.getByTestId("draft-version-badge")).toHaveCount(0);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/10\.000\.000/);
    expect(confirmCounter.getCount()).toBe(0);
  });

  test("E2E-05: Double-clicking confirm only sends 1 POST confirm and records 1 receipt", async ({
    page,
  }) => {
    const confirmCounter = attachConfirmCounter(page);
    await startDemoAndOpenAssistant(page);

    await page.getByTestId("chat-input").fill("Chuyển cho mẹ 200 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");

    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").dblclick();

    const receipt = page.getByTestId("receipt-card");
    await expect(receipt).toBeVisible();
    await expect(receipt).toContainText("SUCCEEDED");
    await expect(receipt).toContainText(/200\.000/);
    expect(confirmCounter.getCount()).toBe(1);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.800\.000/);

    await page.getByRole("link", { name: "Giao dịch" }).click();
    await expect(page).toHaveURL(/\/transactions$/);
    await expect(page.getByRole("main").getByText("Mẹ")).toHaveCount(1);
  });

  test("E2E-06: Edit draft v1->v2 (recipient, amount, note) + confirm, and cancel draft blocks confirm", async ({
    page,
  }) => {
    await startDemoAndOpenAssistant(page);

    await page.getByTestId("chat-input").fill("Chuyển cho An 100 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");

    await page.getByTestId("edit-draft-btn").click();
    const contactSelect = page.getByTestId("edit-contact-select");
    const meOptionValue = await contactSelect
      .locator("option", { hasText: "Mẹ" })
      .first()
      .getAttribute("value");
    expect(meOptionValue).toBeTruthy();
    await contactSelect.selectOption(meOptionValue!);
    await page.getByTestId("edit-amount-input").fill("250000");
    await page.getByTestId("edit-note-input").fill("Tiền chợ");
    await page.getByTestId("edit-save-btn").click();

    await expect(page.getByTestId("draft-version-badge")).toContainText("v2 · AWAITING_CONFIRMATION");
    const draftCard = page.getByTestId("trusted-draft-card");
    await expect(draftCard).toContainText("Mẹ");
    await expect(draftCard).toContainText(/250\.000/);
    await expect(draftCard).toContainText("Tiền chợ");

    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();

    const receipt = page.getByTestId("receipt-card");
    await expect(receipt).toBeVisible();
    await expect(receipt).toContainText("Mẹ");
    await expect(receipt).toContainText(/250\.000/);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.750\.000/);

    // Now create another draft and cancel it before confirm
    const msgPromise = page.waitForResponse(
      (res) => res.url().includes("/messages") && res.request().method() === "POST"
    );
    await page.getByTestId("chat-input").fill("Chuyển cho Bình 150 nghìn");
    await page.getByTestId("chat-send-btn").click();
    const msgJson = (await (await msgPromise).json()) as { data: { draftId: string } };
    const cancelledDraftId = msgJson.data.draftId;
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");

    await page.getByTestId("cancel-draft-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · CANCELLED");
    await expect(page.getByTestId("open-pin-dialog-btn")).toHaveCount(0);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.750\.000/);

    // Direct API confirm on cancelled draft must fail with 409 DRAFT_CANCELLED
    const confirmCancelledStatus = await page.evaluate(async (did) => {
      const r = await fetch(`/api/v1/drafts/${did}/confirm`, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-TrustPay-Request": "web",
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: JSON.stringify({ expectedVersion: 1, demoPin: "246810" }),
      });
      const json = (await r.json()) as { error: { code: string } };
      return { status: r.status, code: json.error.code };
    }, cancelledDraftId);
    expect(confirmCancelledStatus).toEqual({ status: 409, code: "DRAFT_CANCELLED" });
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.750\.000/);
  });

  test("E2E-07: Wrong PIN, over-limit 5,000,001 VND, and insufficient funds show Vietnamese errors with 0 debit", async ({
    page,
  }) => {
    await startDemoAndOpenAssistant(page);

    // 1. Wrong PIN
    await page.getByTestId("chat-input").fill("Chuyển cho mẹ 100 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");

    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("000000");
    await page.getByTestId("confirm-pin-submit-btn").click();
    await expect(page.getByTestId("confirm-error")).toContainText(/PIN demo chưa đúng/i);
    await page.getByRole("button", { name: "Hủy" }).click();

    // 2. Over limit via Edit (5,000,001 VND) and Chat (6 million)
    await page.getByTestId("edit-draft-btn").click();
    await page.getByTestId("edit-amount-input").fill("5000001");
    await page.getByTestId("edit-save-btn").click();
    await expect(page.getByTestId("edit-error")).toContainText(/5\.000\.000/);
    await page.getByRole("button", { name: "Đóng" }).click();

    await page.getByTestId("chat-input").fill("Chuyển cho mẹ 6 triệu");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByText(/vượt quá hạn mức tối đa 5\.000\.000/i)).toBeVisible();
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/10\.000\.000/);

    // 3. Insufficient funds: spend 5M + 4M -> 1M left, then attempt 2M
    await page.getByTestId("chat-input").fill("Chuyển cho mẹ 5 triệu");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("trusted-draft-card")).toContainText(/5\.000\.000/);
    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/5\.000\.000/);

    await page.getByTestId("chat-input").fill("Chuyển cho An 4 triệu");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("trusted-draft-card")).toContainText(/4\.000\.000/);
    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/1\.000\.000/);

    await page.getByTestId("chat-input").fill("Chuyển cho Bình 2 triệu");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("trusted-draft-card")).toContainText(/2\.000\.000/);
    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();

    const terminalCard = page.getByTestId("terminal-confirmation-card");
    await expect(terminalCard).toBeVisible();
    await expect(terminalCard).toContainText("INSUFFICIENT_FUNDS");
    await expect(terminalCard).toContainText(/không đủ số dư/i);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/1\.000\.000/);

    // Verify /security decision filter works on live timeline
    await page.getByRole("link", { name: "AgentShield" }).click();
    await expect(page).toHaveURL(/\/security$/);
    await page.getByTestId("security-filter-decision").selectOption("BLOCK");
    await expect(page.getByRole("main")).toContainText("INSUFFICIENT_FUNDS");
    await expect(page.getByRole("main")).toContainText("DEMO_PIN_INVALID");
    await expect(page.getByRole("main")).not.toContainText("DRAFT_PREPARED");
  });

  test("E2E-08: Timeout / 503 recovery & 202 PENDING polling (1s->2s->4s) with 0 auto-retry confirm", async ({
    page,
  }) => {
    test.setTimeout(45_000);
    const confirmCounter = attachConfirmCounter(page);
    await startDemoAndOpenAssistant(page);

    // Subcase A: Backend commits 200, browser receives synthetic 503 CONFIRMATION_OUTCOME_UNAVAILABLE -> GET lookup recovers receipt with 0 retry
    await page.getByTestId("chat-input").fill("Chuyển cho mẹ 200 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");

    await page.route("**/api/v1/drafts/*/confirm", async (route) => {
      const realResp = await route.fetch();
      expect(realResp.status()).toBe(200);
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({
          error: {
            code: "CONFIRMATION_OUTCOME_UNAVAILABLE",
            message: "Chưa xác minh được kết quả xác nhận.",
            details: [],
          },
          meta: { requestId: "00000000-0000-4000-8000-000000000001" },
        }),
      });
    });

    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();

    await expect(page.getByTestId("receipt-card")).toBeVisible();
    await expect(page.getByTestId("receipt-card")).toContainText(/200\.000/);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.800\.000/);
    expect(confirmCounter.getCount()).toBe(1);

    await page.unroute("**/api/v1/drafts/*/confirm");

    // Subcase B: 202 PENDING + GET lookup returns 404/503 -> polls 1s->2s->4s, stays UNKNOWN (never FAILED), 0 auto-retry
    confirmCounter.reset();
    let statusLookupCalls = 0;

    await page.getByTestId("chat-input").fill("Chuyển cho An 100 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("trusted-draft-card")).toContainText("An");

    await page.route("**/api/v1/drafts/*/confirm", async (route) => {
      const urlParts = route.request().url().split("/");
      const draftId = urlParts[urlParts.length - 2];
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          data: {
            operation: "TRANSFER",
            draftId,
            draftVersion: 1,
            status: "PENDING",
            transactionId: null,
            reasonCode: null,
            receipt: null,
          },
          meta: { requestId: "00000000-0000-4000-8000-000000000002" },
        }),
      });
    });

    await page.route("**/api/v1/confirmations/status*", async (route) => {
      statusLookupCalls += 1;
      const status = statusLookupCalls === 2 ? 404 : 503;
      const code = status === 404 ? "CONFIRMATION_NOT_FOUND" : "CONFIRMATION_OUTCOME_UNAVAILABLE";
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify({
          error: { code, message: "Chưa xác minh được.", details: [] },
          meta: { requestId: "00000000-0000-4000-8000-000000000003" },
        }),
      });
    });

    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();

    const recoveryCard = page.getByTestId("recovery-status-card");
    await expect(recoveryCard).toBeVisible();
    await expect(recoveryCard).toContainText("UNKNOWN", { timeout: 15_000 });
    await expect(page.getByTestId("recovery-recheck-btn")).toBeEnabled({ timeout: 15_000 });
    await expect(recoveryCard).not.toContainText("FAILED");
    expect(statusLookupCalls).toBeGreaterThanOrEqual(4);
    expect(confirmCounter.getCount()).toBe(1);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.800\.000/);
  });

  test("E2E-09: Independent contexts are isolated and Reset phiên clears draft/recovery state & revokes old cookie", async ({
    browser,
    request,
  }) => {
    const contextA = await browser.newContext();
    const contextB = await browser.newContext();
    try {
      const pageA = await contextA.newPage();
      const pageB = await contextB.newPage();

      await startDemoAndOpenAssistant(pageA);
      await startDemoAndOpenAssistant(pageB);

      const cookiesA = await contextA.cookies();
      const oldCookieA = cookiesA.find((c) => c.name === "__Host-trustpay_sid")?.value;
      expect(oldCookieA).toBeTruthy();

      const msgPromiseA = pageA.waitForResponse(
        (res) => res.url().includes("/messages") && res.request().method() === "POST"
      );
      await pageA.getByTestId("chat-input").fill("Chuyển cho mẹ 300 nghìn");
      await pageA.getByTestId("chat-send-btn").click();
      const draftIdA = ((await (await msgPromiseA).json()) as { data: { draftId: string } }).data
        .draftId;

      await pageA.getByTestId("open-pin-dialog-btn").click();
      await pageA.locator("#demo-pin-input").fill("246810");
      const confPromiseA = pageA.waitForResponse(
        (res) => res.url().includes("/confirm") && res.request().method() === "POST"
      );
      await pageA.getByTestId("confirm-pin-submit-btn").click();
      const txIdA = ((await (await confPromiseA).json()) as { data: { transactionId: string } }).data
        .transactionId;
      await expect(pageA.getByTestId("receipt-card")).toBeVisible();

      // Context B cannot read A's draft or transaction
      const crossChecks = await pageB.evaluate(
        async ({ did, tid }) => {
          const rDraft = await fetch(`/api/v1/drafts/${did}`, { credentials: "same-origin" });
          const rTx = await fetch(`/api/v1/transactions/${tid}`, { credentials: "same-origin" });
          return { draftStatus: rDraft.status, txStatus: rTx.status };
        },
        { did: draftIdA, tid: txIdA }
      );
      expect(crossChecks).toEqual({ draftStatus: 404, txStatus: 404 });

      // Context A creates an active draft & enters recovery state, then clicks Reset phiên
      await pageA.getByTestId("chat-input").fill("Chuyển cho An 100 nghìn");
      await pageA.getByTestId("chat-send-btn").click();
      await expect(pageA.getByTestId("draft-version-badge")).toContainText(
        "v1 · AWAITING_CONFIRMATION"
      );

      await pageA.route("**/api/v1/drafts/*/confirm", async (route) => {
        const urlParts = route.request().url().split("/");
        const did = urlParts[urlParts.length - 2];
        await route.fulfill({
          status: 202,
          contentType: "application/json",
          body: JSON.stringify({
            data: {
              operation: "TRANSFER",
              draftId: did,
              draftVersion: 1,
              status: "PENDING",
              transactionId: null,
              reasonCode: null,
              receipt: null,
            },
            meta: { requestId: "00000000-0000-4000-8000-000000000004" },
          }),
        });
      });
      await pageA.getByTestId("open-pin-dialog-btn").click();
      await pageA.locator("#demo-pin-input").fill("246810");
      await pageA.getByTestId("confirm-pin-submit-btn").click();
      await expect(pageA.getByTestId("recovery-status-card")).toBeVisible();

      const resetResp = pageA.waitForResponse(
        (res) => res.url().includes("/api/v1/demo/reset") && res.request().method() === "POST"
      );
      await pageA.getByTestId("reset-session-btn").click();
      expect((await resetResp).status()).toBe(200);

      await expect(pageA.getByTestId("wallet-balance-sidebar")).toContainText(/10\.000\.000/);
      await expect(pageA.getByTestId("recovery-status-card")).toHaveCount(0);
      await expect(pageA.getByTestId("draft-version-badge")).toHaveCount(0);

      // Old cookie from Context A is now 401 AUTH_REQUIRED
      const staleRes = await request.get("http://localhost:3000/api/v1/wallet", {
        headers: { Cookie: `__Host-trustpay_sid=${oldCookieA!}` },
      });
      expect(staleRes.status()).toBe(401);
      expect(((await staleRes.json()) as { error: { code: string } }).error.code).toBe(
        "AUTH_REQUIRED"
      );
    } finally {
      await contextA.close();
      await contextB.close();
    }
  });
});
