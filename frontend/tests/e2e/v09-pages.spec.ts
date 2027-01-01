import { expect, test } from "@playwright/test";

// v0.9 screens on the real API. Writes are simulated: the settings of the user are left alone.
const API = process.env.E2E_API_URL ?? "http://127.0.0.1:28000";
const CORS = { "access-control-allow-origin": "*", "access-control-allow-methods": "*", "access-control-allow-headers": "*" };

test("a setting shows what it costs before it is applied", async ({ page }) => {
  const saved: Record<string, unknown>[] = [];
  await page.route(`${API}/flow`, async (route) => {
    if (route.request().method() !== "PATCH") return route.fallback();
    saved.push(route.request().postDataJSON());
    return route.fulfill({ json: { changes: {} }, headers: CORS });
  });
  await page.goto("/admin/ingestion");
  const estimate = page.getByTestId("estimate");
  await expect(estimate.getByText("Analyse possible")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Appliquer" })).toBeDisabled();
  await page.getByRole("slider", { name: "Intensité" }).fill("10");
  await expect(estimate.getByText(/articles de plus par heure|En pause/).first()).toBeVisible();
  await expect(estimate.getByText("intensité")).toBeVisible();
  await page.getByRole("spinbutton", { name: "Mémoire accordée" }).fill("100");
  await expect(estimate.getByRole("alert")).toContainText("2048");
  await expect(page.getByRole("button", { name: "Appliquer" })).toBeDisabled();
  await page.getByRole("button", { name: "Annuler" }).click();
  await page.getByRole("radio", { name: /Léger/ }).click();
  await expect(estimate.getByText("mémoire", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Appliquer" }).click();
  await expect.poll(() => saved.length).toBe(1);
  expect(saved[0]).toMatchObject({ profile: "léger", memory_mb: 3072, translate_scope: "titres" });
  expect(saved[0]).not.toHaveProperty("collect");
});

test("the settings go out to a file and come back to be looked at", async ({ page }) => {
  await page.goto("/admin/ingestion");
  await expect(page.getByTestId("estimate").getByText("Analyse possible")).toBeVisible({ timeout: 30_000 });
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Exporter" }).click();
  const stream = await (await download).createReadStream();
  let text = "";
  for await (const part of stream) text += String(part);
  const file = JSON.parse(text);
  expect(file.format).toBe("synoesis-flow");
  file.settings.intensity = 35;
  const input = page.getByLabel("Fichier de réglages");
  await input.setInputFiles({ name: "r.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(file)) });
  await expect(page.getByTestId("estimate").getByText("intensité")).toBeVisible();
  await input.setInputFiles({ name: "r.json", mimeType: "application/json", buffer: Buffer.from('{"format":"autre"}') });
  await expect(page.getByText("Fichier refusé")).toBeVisible();
});

test("a source is found from the address of its site, and a refusal ends there", async ({ page }) => {
  const added: Record<string, unknown>[] = [];
  await page.route(`${API}/flow/discover`, async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ headers: CORS });
    const { url } = route.request().postDataJSON() as { url: string };
    const no = { ok: false, refused: true, reason: "Le site refuse l'accès (HTTP 403).", steps: [], feed: null, entry: null };
    const entry = { id: "exemple", name: "Exemple", kind: "rss", url: "https://exemple.org/feed", language: "fr", country: "FR", reliability: "F", source_kind: "média", license: "Conditions" };
    const yes = { ok: true, refused: false, reason: "", steps: [], feed: { entries: 12, last_at: "2027-01-01T10:00:00Z", titles: ["Un titre"] }, entry };
    return route.fulfill({ json: url.includes("refus") ? no : yes, headers: CORS });
  });
  await page.route(`${API}/flow/sources`, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    added.push(route.request().postDataJSON());
    return route.fulfill({ status: 201, json: { id: "exemple", health_ok: true, health_detail: "" }, headers: CORS });
  });
  await page.goto("/sources");
  const address = page.getByLabel("Adresse du site ou du flux");
  await address.fill("https://refus.example.org");
  await page.getByRole("button", { name: "Chercher le flux" }).click();
  await expect(page.getByTestId("discover-refused")).toContainText("ne contourne pas un refus");
  await expect(page.getByRole("button", { name: "Ajouter en probation" })).toHaveCount(0);
  await address.fill("https://exemple.org");
  await page.getByRole("button", { name: "Chercher le flux" }).click();
  await expect(page.getByTestId("discover-found")).toContainText("Un titre");
  await page.getByRole("textbox", { name: "Pays" }).fill("BE");
  await page.getByRole("button", { name: "Ajouter en probation" }).click();
  await expect.poll(() => added.length).toBe(1);
  expect(added[0]).toMatchObject({ id: "exemple", country: "BE" });
});

test("several sources change at once, and what is proposed waits for a click", async ({ page }) => {
  const changes: { ids: string[] }[] = [];
  await page.route(`${API}/flow/sources`, async (route) => {
    if (route.request().method() !== "PATCH") return route.fallback();
    changes.push(route.request().postDataJSON());
    return route.fulfill({ json: changes[0].ids, headers: CORS });
  });
  await page.goto("/sources");
  const table = page.getByTestId("source-controls");
  await expect(table.getByRole("row").nth(3)).toBeVisible({ timeout: 30_000 });
  await page.getByLabel("Langue", { exact: true }).first().selectOption("ja");
  await page.getByLabel("Tout choisir").check();
  await page.getByRole("toolbar").getByRole("button", { name: "basse" }).click();
  await expect.poll(() => changes.length).toBe(1);
  expect(changes[0].ids.length).toBeGreaterThan(1);
  expect(changes[0]).toMatchObject({ control: { priority: "basse" } });
  await expect(page.getByTestId("proposals")).toContainText(/ReliefWeb|traitées/);
  await expect(page.getByTestId("suggestions")).toBeVisible();
});

test("health shows each stage with its queue and why it waits", async ({ page }) => {
  await page.goto("/health");
  const flow = page.getByTestId("flow-health");
  await expect(flow.getByText("Vecteurs et index")).toBeVisible({ timeout: 60_000 });
  await expect(flow.getByText("Affirmations par règles")).toBeVisible();
  await expect(flow.getByText("Réglée")).toBeVisible();
  await expect(flow.getByText(/en pause|travaille|à jour|attend/).first()).toBeVisible();
});
