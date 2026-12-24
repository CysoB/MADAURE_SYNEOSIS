import { expect, test } from "@playwright/test";

// v0.4 screens on the real API, read only. Each test also fails on an uncaught page error.
test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
});

test("the command center opens on the daily brief, every sentence cited", async ({ page }) => {
  await page.goto("/");
  const brief = page.getByTestId("daily-brief");
  await expect(brief.getByText("Ce qui a changé depuis hier")).toBeVisible();
  for (const fact of await brief.locator("ol > li").all()) {
    await expect(fact.locator("a[target=_blank]").first()).toBeVisible();
    await expect(fact.getByTestId("rating")).toBeVisible();
  }
});

test("dashboard charts have a table view and a CSV export", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page.getByTestId("chart").locator("canvas").first()).toBeVisible();
  await expect(page.getByTestId("chart")).toHaveCount(4);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "CSV" }).first().click();
  expect((await download).suggestedFilename()).toBe("evenements-par-jour.csv");
  await page.getByRole("button", { name: "Tableau" }).first().click();
  await expect(page.getByRole("columnheader", { name: "Moyenne 8 semaines" })).toBeVisible();
});

test("administration shows evaluation, injections and quotas", async ({ page }) => {
  await page.goto("/admin");
  await expect(page.getByTestId("evaluation").getByText("Par langue")).toBeVisible();
  await expect(page.getByTestId("injection").getByText(/document\(s\) piégé/)).toBeVisible();
  await expect(page.getByTestId("quotas")).toBeVisible();
});

test("prospective shows VIEWS beside SYNOESIS, with its source", async ({ page }) => {
  await page.goto("/prospective");
  const panel = page.getByTestId("views-comparison");
  await expect(panel.getByText("SYNOESIS · événements à court terme").first()).toBeVisible();
  await expect(panel.getByRole("link", { name: /VIEWS, Hegre/ }).first()).toBeVisible();
});

test("the registry shows connector, licence and quota", async ({ page }) => {
  await page.goto("/sources");
  for (const name of ["Connecteur", "Licence", "Quota"]) {
    await expect(page.getByRole("columnheader", { name })).toBeVisible();
  }
});
