import { expect, test } from "@playwright/test";

test("loads shell and displays API status", async ({ page }) => {
  await page.route("**/api/v1/health", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "ok", app_name: "DueWatch", version: "0.1.0" }),
    });
  });

  await page.goto("/");

  await expect(page.getByRole("heading", { name: "DueWatch" })).toBeVisible();
  await expect(page.getByText("API reachable")).toBeVisible();

  await page.getByRole("button", { name: /Switch to dark mode/i }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
});

test("displays server waking up state on 503", async ({ page }) => {
  await page.route("**/api/v1/health", async (route) => {
    await route.fulfill({ status: 503, contentType: "text/plain", body: "waking" });
  });

  await page.goto("/");
  await expect(page.getByText("Server waking up")).toBeVisible();
});
