import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:28000";

test("live feed shows its state and the brief can be exported", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("live-state")).toContainText("LIVE");
  await expect(page.getByRole("button", { name: "Exporter en DOCX" }).first()).toBeVisible();
});

test("country profile separates SYNOESIS and VIEWS, lists gaps, exports both formats", async ({ page }) => {
  await page.goto("/countries?country=ML");
  await expect(page.getByRole("heading", { name: "Mali" })).toBeVisible();
  for (const title of ["Situation récente", "Prévisions", "Scénarios et indicateurs", "Lacunes", "Sources qui couvrent le pays"]) {
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
  }
  for (const format of ["DOCX", "PDF"]) {
    const waiting = page.waitForEvent("download");
    await page.getByRole("button", { name: `Exporter en ${format}` }).click();
    expect((await waiting).suggestedFilename()).toMatch(new RegExp(`\\.${format.toLowerCase()}$`));
  }
});

test("coverage says what it measures and compares articles", async ({ page, request }) => {
  await page.goto("/coverage");
  await expect(page.getByTestId("coverage-note")).toContainText("pas l'orientation d'un média");
  const { events } = await (await request.get(`${API}/coverage`)).json();
  test.skip(!events.length, "no covered event in this database");
  await page.goto(`/coverage?event=${events[0].id}`);
  await expect(page.getByTestId("side-by-side")).toBeVisible({ timeout: 90_000 });
  await expect(page.getByRole("heading", { name: "Affirmations alignées" })).toBeVisible();
});

test("source sheet is editable only with where it was read", async ({ page }) => {
  await page.goto("/sources");
  await page.getByRole("button", { name: "Fiche" }).first().click();
  const sheet = page.getByTestId("source-sheet");
  await expect(sheet.getByRole("button", { name: "Enregistrer" })).toBeDisabled();
  await sheet.getByLabel("Où l'avez-vous lu").fill("page « À propos »");
  await expect(sheet.getByRole("button", { name: "Enregistrer" })).toBeEnabled();
});

test("event sheet offers the analyst's two decisions", async ({ page, request }) => {
  const { items } = await (await request.get(`${API}/events?limit=1`)).json();
  test.skip(!items.length, "no event in this database");
  await page.goto(`/events?event=${items[0].id}`);
  const box = page.getByTestId("category-decision");
  await expect(box.getByRole("button", { name: "Valider la catégorie" })).toBeVisible();
  await expect(box.getByRole("button", { name: "Corriger la catégorie" })).toBeDisabled(); // nothing changed yet
});

test("hypothesis matrix is shown and a cell can be corrected", async ({ page, request }) => {
  const { items } = await (await request.get(`${API}/investigations?limit=20`)).json();
  let found: string | null = null;
  for (const item of items) {
    const detail = await (await request.get(`${API}/investigations/${item.id}`)).json();
    if (detail.ach) {
      found = item.id;
      break;
    }
  }
  test.skip(!found, "no investigation with a matrix yet");
  let sent: unknown = null;
  // The correction is intercepted: a test must not write an analyst's decision.
  await page.route("**/investigations/*/ach", async (route) => {
    sent = route.request().postDataJSON();
    await route.fulfill({ json: {} });
  });
  await page.goto(`/investigations?id=${found}`);
  await expect(page.getByTestId("assessment")).toBeVisible();
  await page.getByTestId("ach").getByRole("button", { name: /Changer$/ }).first().click();
  await expect.poll(() => sent).toMatchObject({ evidence_id: expect.any(String), hypothesis_id: expect.any(String) });
});

test("administration shows quotas, queue, disabled connectors and the classifier", async ({ page }) => {
  await page.goto("/admin");
  await expect(page.getByTestId("llm-capacity")).toContainText("Requêtes restantes");
  await expect(page.getByRole("heading", { name: "File du modèle de langue" })).toBeVisible();
  await expect(page.getByTestId("disabled-connectors")).toContainText("FIRMS_MAP_KEY");
  await expect(page.getByRole("heading", { name: "Classifieur d'événements" })).toBeVisible();
});

test("forecast fan gives the shares of the issued distribution", async ({ page }) => {
  await page.goto("/prospective");
  await expect(page.getByTestId("fan").first()).toHaveAttribute("aria-label", /Escalade .* %, Poursuite .* %, Désescalade .* %/);
});

test("nothing moves when reduced motion is asked", async ({ browser }) => {
  const page = await (await browser.newContext({ reducedMotion: "reduce" })).newPage();
  await page.goto("/");
  await expect(page.getByTestId("live-state")).toBeVisible();
  expect(await page.locator(".accent-fade:visible").count()).toBe(0);
});
