import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, type Page, test } from "@playwright/test";

function generateRealWebmOpusBase64(): string {
  const dir = mkdtempSync(join(tmpdir(), "trustpay-e2e-audio-"));
  const out = join(dir, "sample.webm");
  try {
    execFileSync("ffmpeg", [
      "-y",
      "-f",
      "lavfi",
      "-i",
      "sine=frequency=440:duration=1.2",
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

const SAMPLE_WEBM_OPUS_B64 = generateRealWebmOpusBase64();

async function installMockAudioDevices(page: Page, sampleB64: string, denyMic = false) {
  await page.addInitScript(
    ({ b64, deny }) => {
      const bin = atob(b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i += 1) {
        bytes[i] = bin.charCodeAt(i);
      }

      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: {
          getUserMedia: async () => {
            if (deny) {
              throw new DOMException("Permission denied", "NotAllowedError");
            }
            return {
              getTracks: () => [{ stop: () => {} }],
            };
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
          if (this.state === "inactive") {
            return;
          }
          this.state = "inactive";
          const blob = new Blob([bytes], { type: this.mimeType });
          this.ondataavailable?.({ data: blob });
          this.onstop?.();
        }
      }

      Object.defineProperty(window, "MediaRecorder", {
        configurable: true,
        writable: true,
        value: MockMediaRecorder,
      });

      window.HTMLAudioElement.prototype.play = function () {
        window.setTimeout(() => {
          this.onended?.(new Event("ended"));
        }, 120);
        return Promise.resolve();
      };
    },
    { b64: sampleB64, deny: denyMic }
  );
}

async function startDemoAndOpenAssistant(page: Page) {
  await page.goto("/");
  await page.getByTestId("start-demo-btn").click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await page.getByRole("link", { name: "Trợ lý AI" }).click();
  await expect(page).toHaveURL(/\/assistant$/);
}

test.describe("M4 Voice & Multi-Variant E2E (Live PG16 + FastAPI + Next.js)", () => {
  test("E2E-03 + VT-14: Push-to-talk WebM/Opus STT, no auto-submit, TTS, 409 stale, Esc & race guard", async ({
    page,
  }) => {
    await installMockAudioDevices(page, SAMPLE_WEBM_OPUS_B64, false);
    await startDemoAndOpenAssistant(page);

    // VT-14 Accessibility & Disclosure checks
    const micBtn = page.getByTestId("voice-record-btn");
    const box = await micBtn.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.width).toBeGreaterThanOrEqual(44);
    expect(box!.height).toBeGreaterThanOrEqual(44);

    await expect(page.getByTestId("tts-autoread-toggle")).toHaveAttribute("aria-pressed", "false");
    await expect(page.getByTestId("voice-live-status")).toHaveAttribute("aria-live", "polite");
    await expect(page.getByText(/Giọng đọc tổng hợp AI/i)).toBeVisible();

    let messageRequests = 0;
    page.on("request", (req) => {
      if (req.method() === "POST" && req.url().includes("/messages")) {
        messageRequests += 1;
      }
    });

    // Record -> Stop -> Esc cancel works cleanly
    await micBtn.click();
    await expect(page.getByTestId("voice-stop-btn")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("voice-record-btn")).toBeVisible();
    await expect(page.getByTestId("voice-live-status")).toContainText("Sẵn sàng");

    // Real WebM/Opus STT via FastAPI ffprobe validation -> populates composer without auto-submit
    const sttPromise = page.waitForResponse(
      (res) => res.url().includes("/api/v1/voice/transcriptions") && res.request().method() === "POST"
    );
    await page.getByTestId("voice-record-btn").click();
    await page.getByTestId("voice-stop-btn").click();
    const sttRes = await sttPromise;
    expect(sttRes.status()).toBe(200);

    await expect(page.getByTestId("chat-input")).toHaveValue("Chuyển cho mẹ 500 nghìn");
    await expect(page.getByTestId("voice-live-status")).toContainText("Kiểm tra lại transcript");
    expect(messageRequests).toBe(0);

    // User edits transcript before manually clicking Gửi
    await page.getByTestId("chat-input").fill("Chuyển cho mẹ 450 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");
    await expect(page.getByTestId("draft-total-vnd")).toContainText(/450\.000/);

    // Explicit TTS click on v1 assistant message -> 200 audio/mpeg
    const ttsOkPromise = page.waitForResponse(
      (res) => res.url().includes("/api/v1/voice/speech") && res.request().method() === "POST"
    );
    await page.getByTestId("tts-play-btn").first().click();
    const ttsOk = await ttsOkPromise;
    expect(ttsOk.status()).toBe(200);
    expect(ttsOk.headers()["content-type"]).toContain("audio/mpeg");

    // Edit draft v1 -> v2, then replay old v1 message TTS -> 409 SPEECH_SOURCE_STALE without clearing card
    await page.getByTestId("edit-draft-btn").click();
    await page.getByTestId("edit-amount-input").fill("480000");
    await page.getByTestId("edit-save-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v2 · AWAITING_CONFIRMATION");
    await expect(page.getByTestId("draft-total-vnd")).toContainText(/480\.000/);

    const ttsStalePromise = page.waitForResponse(
      (res) => res.url().includes("/api/v1/voice/speech") && res.request().method() === "POST"
    );
    await page.getByTestId("tts-play-btn").first().click();
    const ttsStale = await ttsStalePromise;
    expect(ttsStale.status()).toBe(409);
    await expect(page.getByTestId("voice-error-banner")).toContainText(/thay đổi|hiệu lực/i);
    await expect(page.getByTestId("draft-version-badge")).toContainText("v2 · AWAITING_CONFIRMATION");

    // voiceRevision race guard: delayed STT response must NEVER overwrite user typing
    await page.route("**/api/v1/voice/transcriptions", async (route) => {
      await new Promise((r) => setTimeout(r, 350));
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          data: { transcript: "CHUỖI TRỄ KHÔNG ĐƯỢC GHI ĐÈ", durationMs: 1200 },
          meta: { requestId: "00000000-0000-4000-8000-000000000099" },
        }),
      });
    });

    await page.getByTestId("voice-record-btn").click();
    await page.getByTestId("voice-stop-btn").click();
    await page.getByTestId("chat-input").fill("Chuyển cho An 100 nghìn");
    await page.waitForTimeout(500);
    await expect(page.getByTestId("chat-input")).toHaveValue("Chuyển cho An 100 nghìn");
  });

  test("E2E-03 Fallbacks: Mic permission denied and 429 STT_QUOTA_EXHAUSTED keep text chat working", async ({
    page,
  }) => {
    // 1. Mic permission denied fallback
    await installMockAudioDevices(page, SAMPLE_WEBM_OPUS_B64, true);
    await startDemoAndOpenAssistant(page);

    await page.getByTestId("voice-record-btn").click();
    await expect(page.getByTestId("voice-error-banner")).toContainText(/quyền micro/i);

    await page.getByTestId("chat-input").fill("Chuyển cho Bình 100 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");

    // 2. STT quota exhausted -> disables mic, text input remains enabled
    await installMockAudioDevices(page, SAMPLE_WEBM_OPUS_B64, false);
    await startDemoAndOpenAssistant(page);
    await page.route("**/api/v1/voice/transcriptions", async (route) => {
      await route.fulfill({
        status: 429,
        contentType: "application/json",
        body: JSON.stringify({
          error: {
            code: "STT_QUOTA_EXHAUSTED",
            message: "Bạn đã dùng hết 10 lượt giọng nói trong phiên. Hãy tiếp tục bằng gõ chữ.",
            details: [],
          },
          meta: { requestId: "00000000-0000-4000-8000-000000000098" },
        }),
      });
    });

    await page.getByTestId("voice-record-btn").click();
    await page.getByTestId("voice-stop-btn").click();
    await expect(page.getByTestId("voice-error-banner")).toContainText(/10 lượt giọng nói/i);
    await expect(page.getByTestId("voice-record-btn")).toBeDisabled();

    await page.getByTestId("chat-input").fill("Chuyển cho mẹ 200 nghìn");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("draft-total-vnd")).toContainText(/200\.000/);
  });

  test("E2E-M4-BILL: PAY_BILL reuses shared TrustedDraftCard, note-only edit, confirm 320k, blocks repeat", async ({
    page,
  }) => {
    await startDemoAndOpenAssistant(page);

    await page.getByTestId("chat-input").fill("Thanh toán tiền điện tháng này");
    await page.getByTestId("chat-send-btn").click();

    const draftCard = page.getByTestId("trusted-draft-card");
    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");
    await expect(draftCard).toContainText("Điện lực Demo");
    await expect(page.getByTestId("draft-period-key")).toBeVisible();
    await expect(page.getByTestId("draft-total-vnd")).toContainText(/320\.000/);

    // Edit Dialog for PAY_BILL has locked amount (no edit-amount-input) & allows note edit
    await page.getByTestId("edit-draft-btn").click();
    await expect(page.getByTestId("edit-amount-input")).toHaveCount(0);
    await page.getByTestId("edit-note-input").fill("Tiền điện nhà tháng này");
    await page.getByTestId("edit-save-btn").click();
    await expect(page.getByTestId("draft-version-badge")).toContainText("v2 · AWAITING_CONFIRMATION");

    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();

    const receipt = page.getByTestId("receipt-card");
    await expect(receipt).toBeVisible();
    await expect(receipt).toContainText("SUCCEEDED");
    await expect(receipt).toContainText(/320\.000/);
    await expect(receipt).toContainText("Kỳ hóa đơn");
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.680\.000/);

    // Repeat bill turn must be declined (BILL_ALREADY_PAID) with no duplicate draft
    const repeatTurnPromise = page.waitForResponse(
      (res) => res.url().includes("/messages") && res.request().method() === "POST"
    );
    await page.getByTestId("chat-input").fill("Thanh toán tiền điện tháng này");
    await page.getByTestId("chat-send-btn").click();
    const repeatJson = (await (await repeatTurnPromise).json()) as {
      data: { outcome: string; reasonCode: string };
    };
    expect(repeatJson.data.outcome).toBe("DECLINED");
    expect(repeatJson.data.reasonCode).toBe("BILL_ALREADY_PAID");
  });

  test("E2E-M4-CINEMA: CINEMA_CHECKOUT qty 2->3 PATCH recalculation, confirm 270k, and unverified merchant block", async ({
    page,
  }) => {
    await startDemoAndOpenAssistant(page);

    await page.getByTestId("chat-input").fill("Đặt 2 vé xem phim dưới 400 nghìn");
    await page.getByTestId("chat-send-btn").click();

    await expect(page.getByTestId("draft-version-badge")).toContainText("v1 · AWAITING_CONFIRMATION");
    await expect(page.getByTestId("trusted-draft-card")).toContainText("Rạp Chiếu Phim Demo");
    await expect(page.getByTestId("draft-cart-items")).toContainText("Vé 2D Tiêu Chuẩn × 2");
    await expect(page.getByTestId("draft-total-vnd")).toContainText(/180\.000/);

    // Edit Dialog updates qty 2 -> 3; backend recalculates 270.000 đ
    await page.getByTestId("edit-draft-btn").click();
    await expect(page.getByTestId("edit-amount-input")).toHaveCount(0);
    await page.getByTestId("edit-cart-qty-0").fill("3");
    await page.getByTestId("edit-note-input").fill("Ghế giữa hàng G");
    await page.getByTestId("edit-save-btn").click();

    await expect(page.getByTestId("draft-version-badge")).toContainText("v2 · AWAITING_CONFIRMATION");
    await expect(page.getByTestId("draft-cart-items")).toContainText("Vé 2D Tiêu Chuẩn × 3");
    await expect(page.getByTestId("draft-total-vnd")).toContainText(/270\.000/);

    await page.getByTestId("open-pin-dialog-btn").click();
    await page.locator("#demo-pin-input").fill("246810");
    await page.getByTestId("confirm-pin-submit-btn").click();

    const receipt = page.getByTestId("receipt-card");
    await expect(receipt).toBeVisible();
    await expect(receipt).toContainText("SUCCEEDED");
    await expect(receipt).toContainText("Vé 2D Tiêu Chuẩn × 3");
    await expect(receipt).toContainText(/270\.000/);
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.730\.000/);

    // Unverified cinema merchant is blocked by ToolGateway/Policy
    const unverifiedPromise = page.waitForResponse(
      (res) => res.url().includes("/messages") && res.request().method() === "POST"
    );
    await page.getByTestId("chat-input").fill("Đặt 2 vé tại Rạp Giá Rẻ Chưa Xác Minh");
    await page.getByTestId("chat-send-btn").click();
    const unverifiedJson = (await (await unverifiedPromise).json()) as {
      data: { outcome: string; reasonCode: string };
    };
    expect(unverifiedJson.data.outcome).toBe("DECLINED");
    expect(unverifiedJson.data.reasonCode).toBe("MERCHANT_UNVERIFIED");
    await expect(page.getByTestId("wallet-balance-sidebar")).toContainText(/9\.730\.000/);
  });
});
