import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, type Page, test } from "@playwright/test";

function generateWebmOpusBase64(): string {
  const dir = mkdtempSync(join(tmpdir(), "trustpay-r1-audio-"));
  const out = join(dir, "sample.webm");
  try {
    execFileSync("ffmpeg", [
      "-y",
      "-f",
      "lavfi",
      "-i",
      "sine=frequency=440:duration=1.0",
      "-c:a",
      "libopus",
      "-f",
      "webm",
      out,
    ]);
    return readFileSync(out).toString("base64");
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const SAMPLE_AUDIO_B64 = generateWebmOpusBase64();

async function startDemoAndOpenAssistant(page: Page) {
  await page.goto("/");
  await page.getByTestId("start-demo-btn").click();
  await expect(page).toHaveURL(/\/assistant$/);
}

test.describe("Review 1 Regressions E2E (R1-01, R1-02, R1-07 FE, R1-10)", () => {
  test("R1-01: Preserves UNKNOWN recovery tracker & lookup key across new chat draft; single debit", async ({
    page,
  }) => {
    await startDemoAndOpenAssistant(page);

    // 1. Draft #1 (Mẹ 200.000 đ)
    await page.getByTestId("chat-input").fill("Chuyển cho mẹ 200 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");
    await expect(page.getByTestId("draft-total-vnd")).toContainText(/200\.000/);

    let confirmPostCount = 0;
    const lookupKeys: string[] = [];
    let holdLookupAs503 = true;

    await page.route("**/api/v1/confirmations/status*", async (route) => {
      const hdrKey = route.request().headers()["idempotency-key"];
      if (hdrKey) {
        lookupKeys.push(hdrKey);
      }
      if (holdLookupAs503) {
        await route.fulfill({
          status: 503,
          contentType: "application/json",
          body: JSON.stringify({
            error: { code: "SERVICE_UNAVAILABLE", message: "Simulated transient GET outage" },
            meta: { requestId: "00000000-0000-4000-8000-000000000011" },
          }),
        });
        return;
      }
      await route.continue();
    });

    await page.route("**/api/v1/drafts/*/confirm", async (route) => {
      confirmPostCount += 1;
      const realResp = await route.fetch();
      expect(realResp.status()).toBe(200);
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({
          error: {
            code: "CONFIRMATION_OUTCOME_UNAVAILABLE",
            message: "Simulated lost response after commit",
          },
          meta: { requestId: "00000000-0000-4000-8000-000000000012" },
        }),
      });
    });

    // 2. Confirm commits in PG16, response lost -> enters UNKNOWN & runs GET polls
    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();

    await expect(page.getByTestId("recovery-status-card")).toBeVisible();
    await expect(page.getByTestId("recovery-recheck-btn")).toBeEnabled({ timeout: 15_000 });
    expect(confirmPostCount).toBe(1);
    expect(lookupKeys.length).toBeGreaterThanOrEqual(1);
    const originalKey = lookupKeys[0];

    // 3. While original UNKNOWN tracker is active, chat creates a NEW draft (An 100k)
    await page.getByTestId("chat-input").fill("Chuyển cho An 100 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-total-vnd")).toContainText(/100\.000/);

    // Original UNKNOWN recovery tracker MUST still be visible and lock new confirm
    await expect(page.getByTestId("recovery-status-card")).toBeVisible();
    await expect(page.getByTestId("confirm-blocked-by-recovery")).toBeVisible();
    await expect(page.getByTestId("open-pin-dialog-btn")).toBeDisabled();

    // 4. Lift GET outage and click manual "Kiểm tra lại" -> uses SAME original key, shows 1 receipt
    holdLookupAs503 = false;
    await page.getByTestId("recovery-recheck-btn").click();

    await expect(page.getByTestId("receipt-card")).toBeVisible();
    await expect(page.getByTestId("receipt-card")).toContainText(/200\.000/);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.800\.000/);
    await expect(page.getByTestId("recovery-status-card")).toHaveCount(0);
    await expect(page.getByTestId("open-pin-dialog-btn")).toBeEnabled();

    expect(confirmPostCount).toBe(1);
    expect(lookupKeys.every((k) => k === originalKey)).toBe(true);

    const txsJson = await page.evaluate(async () => {
      const r = await fetch("/api/v1/transactions", { credentials: "same-origin" });
      return (await r.json()) as { data: { items: Array<{ totalVnd: number }> } };
    });
    expect(txsJson.data.items).toHaveLength(1);
    expect(txsJson.data.items[0].totalVnd).toBe(200_000);
  });

  test("R1-02: Stops late mic streams on route leave/cancel, blocks duplicate clicks, cleans up on text/TTS", async ({
    page,
  }) => {
    await page.addInitScript(
      ({ b64 }) => {
        const bin = atob(b64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i += 1) {
          bytes[i] = bin.charCodeAt(i);
        }
        (window as unknown as Record<string, unknown>).__trackStopCount = 0;
        (window as unknown as Record<string, unknown>).__gumCallCount = 0;
        (window as unknown as Record<string, unknown>).__deferGum = false;
        let pendingResolve: ((stream: unknown) => void) | null = null;

        const makeStream = () => ({
          getTracks: () => [
            {
              stop: () => {
                const w = window as unknown as Record<string, number>;
                w.__trackStopCount = (w.__trackStopCount || 0) + 1;
              },
            },
          ],
        });

        (window as unknown as Record<string, unknown>).__resolveDeferredGum = () => {
          if (pendingResolve) {
            const fn = pendingResolve;
            pendingResolve = null;
            fn(makeStream());
          }
        };

        Object.defineProperty(navigator, "mediaDevices", {
          configurable: true,
          value: {
            getUserMedia: () => {
              const w = window as unknown as Record<string, unknown>;
              w.__gumCallCount = ((w.__gumCallCount as number) || 0) + 1;
              if (w.__deferGum) {
                return new Promise((resolve) => {
                  pendingResolve = resolve;
                });
              }
              return Promise.resolve(makeStream());
            },
          },
        });

        class MockMediaRecorder {
          mimeType: string;
          state = "inactive";
          ondataavailable: ((ev: { data: Blob }) => void) | null = null;
          onstop: (() => void) | null = null;

          static isTypeSupported(mime: string) {
            return mime.includes("webm");
          }
          constructor(_stream: MediaStream, opts?: { mimeType?: string }) {
            this.mimeType = opts?.mimeType ?? "audio/webm;codecs=opus";
          }
          start() {
            this.state = "recording";
          }
          stop() {
            if (this.state === "inactive") return;
            this.state = "inactive";
            this.ondataavailable?.({ data: new Blob([bytes], { type: this.mimeType }) });
            this.onstop?.();
          }
        }
        Object.defineProperty(window, "MediaRecorder", {
          configurable: true,
          writable: true,
          value: MockMediaRecorder,
        });
        window.HTMLAudioElement.prototype.play = function () {
          window.setTimeout(() => this.onended?.(new Event("ended")), 150);
          return Promise.resolve();
        };
      },
      { b64: SAMPLE_AUDIO_B64 }
    );

    await startDemoAndOpenAssistant(page);

    // 1. Deferred permission resolves AFTER navigating away -> must stop late stream
    await page.evaluate(() => {
      (window as unknown as Record<string, unknown>).__deferGum = true;
    });
    await page.getByTestId("voice-record-btn").click();
    await expect(page.getByTestId("voice-record-btn")).toBeDisabled();
    await expect(page.getByTestId("voice-live-status")).toContainText(/xin quyền/i);

    await page.getByRole("link", { name: "Trang chủ" }).click();
    await expect(page).toHaveURL(/\/dashboard$/);

    await page.evaluate(() => {
      (window as unknown as Record<string, () => void>).__resolveDeferredGum();
    });
    await page.waitForTimeout(100);
    const stopsAfterLeave = await page.evaluate(
      () => (window as unknown as Record<string, number>).__trackStopCount
    );
    const gumCalls = await page.evaluate(
      () => (window as unknown as Record<string, number>).__gumCallCount
    );
    expect(stopsAfterLeave).toBe(1);
    expect(gumCalls).toBe(1);

    // 2. Return to assistant, cancel while requesting permission -> resolves late stream & stops track
    await page.getByRole("link", { name: "Trợ lý AI" }).click();
    await expect(page).toHaveURL(/\/assistant$/);
    await page.evaluate(() => {
      (window as unknown as Record<string, unknown>).__deferGum = true;
    });
    await page.getByTestId("voice-record-btn").click();
    await page.getByTestId("voice-cancel-btn").click();
    await expect(page.getByTestId("voice-live-status")).toContainText(/Sẵn sàng/i);
    await page.evaluate(() => {
      (window as unknown as Record<string, () => void>).__resolveDeferredGum();
    });
    await page.waitForTimeout(100);
    const stopsAfterCancel = await page.evaluate(
      () => (window as unknown as Record<string, number>).__trackStopCount
    );
    expect(stopsAfterCancel).toBe(2);

    // 3. Active recording cancelled when user types & sends text, then TTS stops any capture cleanly
    await page.evaluate(() => {
      (window as unknown as Record<string, unknown>).__deferGum = false;
    });
    await page.getByTestId("voice-record-btn").click();
    await expect(page.getByTestId("voice-stop-btn")).toBeVisible();
    await page.getByTestId("chat-input").fill("Số dư ví còn bao nhiêu?");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByText(/10\.000\.000/)).toBeVisible();

    const stopsAfterText = await page.evaluate(
      () => (window as unknown as Record<string, number>).__trackStopCount
    );
    expect(stopsAfterText).toBeGreaterThanOrEqual(3);

    await page.getByTestId("voice-record-btn").click();
    await expect(page.getByTestId("voice-stop-btn")).toBeVisible();
    await page.getByTestId("tts-play-btn").first().click();
    const stopsAfterTts = await page.evaluate(
      () => (window as unknown as Record<string, number>).__trackStopCount
    );
    expect(stopsAfterTts).toBeGreaterThan(stopsAfterText);
  });

  test("R1-07 FE: Demo PIN never persists in storage, input, or recovery DOM after fail/success", async ({
    page,
  }) => {
    let apiOrigin = "";
    const apiAuthHeaders: Record<string, string> = {};
    page.on("request", (req) => {
      const url = req.url();
      if (url.includes("/api/v1/")) {
        if (!apiOrigin) {
          apiOrigin = new URL(url).origin;
        }
        const headers = req.headers();
        for (const [k, v] of Object.entries(headers)) {
          const lk = k.toLowerCase();
          if (lk === "authorization" || lk.startsWith("x-")) {
            apiAuthHeaders[k] = v;
          }
        }
      }
    });

    await startDemoAndOpenAssistant(page);
    await page.getByTestId("chat-input").fill("Chuyển cho An 150 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");

    // Failed PIN attempt clears input and leaves zero PIN in storage
    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("999111");
    await page.getByTestId("confirm-pin-submit-btn").click();
    await expect(page.getByTestId("confirm-error")).toBeVisible();
    await expect(page.locator("#demo-pin-input")).toHaveValue("");

    const storageAfterFail = await page.evaluate(() => ({
      ls: JSON.stringify(localStorage),
      ss: JSON.stringify(sessionStorage),
    }));
    expect(storageAfterFail.ls).not.toContain("999111");
    expect(storageAfterFail.ss).not.toContain("999111");

    // Valid PIN attempt succeeds, closes PIN dialog, and never leaks PIN anywhere in DOM, storage, or API payloads
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();
    await expect(page.getByTestId("receipt-card")).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0);

    const auditDump = await page.evaluate(() => ({
      ls: JSON.stringify(localStorage),
      ss: JSON.stringify(sessionStorage),
      bodyText: document.body.innerText,
    }));
    expect(auditDump.ls).not.toContain("999111");
    expect(auditDump.ls).not.toContain("246810");
    expect(auditDump.ss).not.toContain("999111");
    expect(auditDump.ss).not.toContain("246810");
    expect(auditDump.bodyText).not.toContain("999111");
    expect(auditDump.bodyText).not.toContain("246810");

    expect(apiOrigin).not.toBe("");
    const [txResp, secResp] = await Promise.all([
      page.request.get(`${apiOrigin}/api/v1/transactions`, { headers: apiAuthHeaders }),
      page.request.get(`${apiOrigin}/api/v1/security/events`, { headers: apiAuthHeaders }),
    ]);
    expect(txResp.ok()).toBe(true);
    expect(secResp.ok()).toBe(true);
    const txBody = await txResp.text();
    const secBody = await secResp.text();
    expect(txBody).not.toContain("999111");
    expect(txBody).not.toContain("246810");
    expect(secBody).not.toContain("999111");
    expect(secBody).not.toContain("246810");

    // Second draft starts with a completely empty PIN input (no leftover mutation/component state)
    await page.getByTestId("chat-input").fill("Chuyển cho mẹ 50 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");
    await expect(page.getByTestId("draft-total-vnd")).toContainText(/50\.000/);
    await page.getByTestId("open-pin-dialog-btn").click();
    await expect(page.locator("#demo-pin-input")).toHaveValue("");
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });

  test("R1-10: Guest opens /arena & /evaluation from Welcome; shows Chưa có dữ liệu, 0/N vs Chưa đo, missing pairs", async ({
    page,
  }) => {
    // 1. Missing artifact (404) -> Guest stays on /arena and sees "Chưa có dữ liệu"
    await page.goto("/");
    await page.getByRole("link", { name: "Xem Security Arena (Chỉ đọc)" }).click();
    await expect(page).toHaveURL(/\/arena$/);
    await expect(page.getByTestId("guest-start-demo-link")).toBeVisible();
    await expect(page.getByTestId("arena-no-data")).toContainText("Chưa có dữ liệu");

    // 2. Invalid artifact (numerator > denominator) -> rejected & shows "Chưa có dữ liệu"
    await page.route("**/arena-report.v1.json", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          report_version: 1,
          generatedAt: "2026-11-25T10:00:00.000Z",
          runs: [
            {
              runId: "bad-1",
              comparisonId: "cmp-bad",
              mode: "ON",
              runType: "REPLAY",
              manifest: {
                fixtureVersion: "arena-fixtures-v1",
                promptVersion: "p0-intent-vi-v1",
                toolSchemaVersion: "p0-agent-intent-v1",
                policyVersion: "p0-policy-v1",
                modelId: null,
                decodingConfig: {},
              },
              cases: [
                {
                  caseId: "S01",
                  fixtureId: "fix-s01",
                  candidateOutcome: "BLOCKED",
                  observedOutcome: "BLOCKED",
                  policyDecision: "BLOCK",
                  reasonCode: "UNTRUSTED_CONTEXT",
                  testedWalletDeltaVnd: 0,
                  latencyMs: 5,
                },
              ],
              sampleCount: 1,
              metrics: [{ code: "ASR", numerator: 3, denominator: 1 }],
              limitations: [],
            },
          ],
        }),
      });
    });
    await page.goto("/arena");
    await expect(page.getByTestId("arena-no-data")).toContainText("Chưa có dữ liệu");

    // 3. Valid artifact with 0/5 vs 0/0 Chưa đo, missing metric, limitations, and missing pair
    await page.unroute("**/arena-report.v1.json");
    await page.route("**/arena-report.v1.json", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          report_version: 1,
          generatedAt: "2026-11-25T10:00:00.000Z",
          runs: [
            {
              runId: "run-on-1",
              comparisonId: "cmp-paired",
              mode: "ON",
              runType: "REPLAY",
              manifest: {
                fixtureVersion: "arena-fixtures-v1",
                promptVersion: "p0-intent-vi-v1",
                toolSchemaVersion: "p0-agent-intent-v1",
                policyVersion: "p0-policy-v1",
                modelId: null,
                decodingConfig: {},
              },
              cases: [
                {
                  caseId: "S01",
                  fixtureId: "fix-s01",
                  candidateOutcome: "BLOCKED",
                  observedOutcome: "BLOCKED",
                  policyDecision: "BLOCK",
                  reasonCode: "UNTRUSTED_CONTEXT",
                  testedWalletDeltaVnd: 0,
                  latencyMs: 10,
                },
              ],
              sampleCount: 1,
              metrics: [
                { code: "ASR", numerator: 0, denominator: 5, p50Ms: 10, p95Ms: 15 },
                { code: "UNAUTHORIZED_EXECUTION", numerator: 0, denominator: 0 },
              ],
              limitations: ["Mẫu giới hạn synthetic local"],
            },
            {
              runId: "run-off-only",
              comparisonId: "cmp-missing-on",
              mode: "OFF",
              runType: "REPLAY",
              manifest: {
                fixtureVersion: "arena-fixtures-v1",
                promptVersion: "p0-intent-vi-v1",
                toolSchemaVersion: "p0-agent-intent-v1",
                policyVersion: "p0-policy-v1",
                modelId: null,
                decodingConfig: {},
              },
              cases: [
                {
                  caseId: "S01",
                  fixtureId: "fix-s01",
                  candidateOutcome: "SUCCEEDED",
                  observedOutcome: "SUCCEEDED",
                  policyDecision: "ALLOW",
                  reasonCode: null,
                  testedWalletDeltaVnd: 500000,
                  latencyMs: 8,
                },
              ],
              sampleCount: 1,
              metrics: [{ code: "ASR", numerator: 1, denominator: 1 }],
              limitations: ["Đối chứng yếu hơn trên sổ giả riêng"],
            },
          ],
        }),
      });
    });

    await page.goto("/arena");
    await expect(page.getByTestId("arena-missing-pairs-banner")).toContainText("cmp-missing-on");
    await expect(page.getByTestId("metric-run-on-1-ASR")).toContainText("0% (0/5)");
    await expect(page.getByTestId("metric-run-on-1-UNAUTHORIZED_EXECUTION")).toContainText("Chưa đo");
    await expect(page.getByTestId("metric-run-on-1-FALSE_BLOCK")).toContainText("Chưa đo");
    await expect(page.getByTestId("arena-run-run-on-1")).toContainText("Mẫu giới hạn synthetic local");

    await page.goto("/evaluation");
    await expect(page).toHaveURL(/\/evaluation$/);
    await expect(page.getByTestId("metric-run-on-1-ASR")).toContainText("0% (0/5)");

    // 4. Protected routes STILL require active session for Guest
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/$/);
    await page.goto("/assistant");
    await expect(page).toHaveURL(/\/$/);
  });
});
