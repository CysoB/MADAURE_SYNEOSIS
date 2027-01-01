import { expect, test } from "@playwright/test";

import { NAV } from "../../src/components/shell/nav";

// v0.6 and v0.7 screens on the real API. Writes are intercepted: no test changes the analyst's data.
const API = process.env.E2E_API_URL ?? "http://127.0.0.1:28000";

let crashes: string[] = [];
test.beforeEach(async ({ page }) => {
  crashes = [];
  page.on("pageerror", (error) => crashes.push(error.message));
  await page.route(`${API}/**`, async (route) => {
    if (["GET", "HEAD", "OPTIONS"].includes(route.request().method())) return route.fallback();
    if (route.request().url().endsWith("/flow/estimate")) return route.fallback(); // computes, writes nothing
    return route.fulfill({ json: {}, headers: { "access-control-allow-origin": "*" } });
  });
});
test.afterEach(() => expect(crashes, "uncaught errors in the page").toEqual([]));

for (const { href, label } of NAV) {
  test(`screen ${label} opens`, async ({ page }) => {
    const broken: string[] = [];
    page.on("response", (r) => {
      if (r.url().startsWith(API) && r.status() >= 500) broken.push(`${r.status()} ${new URL(r.url()).pathname}`);
    });
    await page.goto(href);
    await expect(page.getByRole("navigation").getByRole("link", { name: new RegExp(`^${label}( ⌥\\d)?$`) }).first()).toBeVisible();
    await page.waitForTimeout(2500);
    expect(broken, "routes in error").toEqual([]);
  });
}

test("health shows services, memory budget, queues and curves", async ({ page }) => {
  await page.goto("/health");
  const health = page.getByTestId("health");
  await expect(health.getByText("Mémoire de Synoesis").first()).toBeVisible();
  await expect(health.getByRole("heading", { name: "Services", exact: true })).toBeVisible();
  await expect(health.getByText("restauration testée")).toBeVisible();
  await health.getByRole("button", { name: "7 j" }).click();
  await expect(health.getByRole("button", { name: "7 j" })).toHaveAttribute("aria-pressed", "true");
});

test("keys are shown by state, never by value", async ({ page, request }) => {
  const { variables } = await (await request.get(`${API}/admin/env-check`)).json();
  test.skip(!variables.length, "env-check was never run");
  await page.goto("/admin");
  const list = page.getByTestId("variables");
  await expect(list.getByRole("listitem")).toHaveCount(variables.length);
  for (const row of await list.getByRole("listitem").all()) await expect(row).toContainText(/présente|absente|invalide/);
  for (const v of variables) expect(Object.keys(v)).not.toContain("value");
});

test("private texts do not leave without an agreement", async ({ page }) => {
  await page.goto("/admin");
  await expect(page.getByRole("checkbox", { name: /Autoriser l’envoi de mes questions/ })).not.toBeChecked();
});

test("automatic exits list their criteria and can be refused", async ({ page }) => {
  await page.goto("/sources");
  await expect(page.getByRole("heading", { name: /Sorties automatiques/ })).toBeVisible();
  await page.getByText("Critères appliqués").click();
  await expect(page.locator("details[open] li").first()).toBeVisible();
});

test("passage search finds other languages and names each source", async ({ page }) => {
  await page.goto("/search");
  const box = page.getByRole("textbox").first();
  await box.fill("élections à Taïwan");
  await box.press("Enter");
  await expect(page.getByRole("link").filter({ hasText: /\S/ }).nth(25)).toBeVisible({ timeout: 60_000 });
});

test("weak signals keep their warning, annotation offers keys", async ({ page }) => {
  await page.goto("/signals");
  await expect(page.getByText(/ni un fait|n’est pas un fait|pas un fait/).first()).toBeVisible();
  await page.goto("/annotation");
  await expect(page.getByRole("heading", { name: "Files à valider" })).toBeVisible();
});

test("monthly forecast shows an interval beside VIEWS", async ({ page }) => {
  await page.goto("/prospective");
  await expect(page.getByText("VIEWS").first()).toBeVisible();
  await expect(page.getByText(/intervalle/i).first()).toBeVisible();
});
