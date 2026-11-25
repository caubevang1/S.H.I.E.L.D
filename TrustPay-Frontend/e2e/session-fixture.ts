import { expect, type Page } from "@playwright/test";

async function demoRequest(page: Page, path: string, status: number) {
  const origin = new URL(page.url()).origin;
  const response = await page.request.post(path, {
    headers: { Origin: origin, "X-TrustPay-Request": "web" },
  });
  expect(response.status()).toBe(status);
}

export async function startDemoAndOpenAssistant(page: Page) {
  await page.context().clearCookies({ name: "__Host-trustpay_sid" });
  await page.goto("/login");
  await demoRequest(page, "/api/v1/demo/sessions", 201);
  await page.goto("/assistant");
  await expect(page.getByTestId("chat-input")).toBeVisible();
}

export async function resetDemoSession(page: Page) {
  await demoRequest(page, "/api/v1/demo/reset", 200);
  await page.reload();
}
