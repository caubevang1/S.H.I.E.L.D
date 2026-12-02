import { expect, test } from "@playwright/test";
import { startDemoAndOpenAssistant } from "./session-fixture";

test("Mobile composer and PIN stay reachable with the transaction review in view", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 760 });
  await startDemoAndOpenAssistant(page);

  await page.goto("/");
  const requests: unknown[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && /\/conversations\/[^/]+\/messages$/.test(request.url())) {
      requests.push(request.postDataJSON());
    }
  });

  const composer = page.getByRole("textbox", { name: "Yêu cầu của bạn" });
  const send = page.getByRole("button", { name: "Gửi yêu cầu" });
  await page.getByRole("button", { name: "Chuyển tiền" }).click();
  await expect(composer).toBeFocused();
  await expect(send).toBeDisabled();
  await expect(page).toHaveURL(/\/$/);
  expect(requests).toEqual([]);

  await composer.fill("Chuyển cho mẹ 200 nghìn");
  await send.click();
  await expect(page).toHaveURL(/\/assistant\?entry=[a-f0-9-]+$/);
  await expect(page.getByRole("log").locator('[data-message-role="USER"]')).toHaveCount(1);
  expect(requests).toEqual([{ text: "Chuyển cho mẹ 200 nghìn" }]);

  const review = page.getByRole("log").locator('[data-message-role="ASSISTANT"]').getByTestId("trusted-draft-card");
  await expect(review).toContainText("200.000");
  const confirm = review.getByTestId("open-pin-dialog-btn");
  await expect.poll(async () => {
    const button = await confirm.boundingBox();
    const dock = await page.locator(".assistant-dock").boundingBox();
    return Boolean(button && dock && button.y >= 0 && button.y + button.height <= dock.y);
  }).toBe(true);
  await page.getByRole("link", { name: "Xem lại giao dịch" }).click();
  await expect(review).toBeInViewport();
  await expect(composer).toBeInViewport();
  await page.getByTestId("open-pin-dialog-btn").click();

  const pinDialog = page.getByRole("dialog", { name: "Xác nhận bằng mã PIN" });
  await expect(pinDialog).toBeInViewport();
  await expect(pinDialog.getByLabel("Mã PIN (6 chữ số)")).toBeInViewport();
  await expect(pinDialog.getByTestId("confirm-pin-submit-btn")).toBeInViewport();
  await pinDialog.getByRole("button", { name: "Hủy" }).click();
  await expect(pinDialog).toHaveCount(0);

  for (const width of [360, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: 760 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }

  await page.reload();
  await expect(page.getByRole("log")).toContainText("Bạn muốn làm gì trong ví?");
  await expect(review).toHaveCount(0);
  expect(requests).toHaveLength(1);
});
