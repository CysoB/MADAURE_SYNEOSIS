import { expect, test } from "@playwright/test";

// v0.8 screens on the real API. The answer of the assistant is simulated: no quota is spent.
const API = process.env.E2E_API_URL ?? "http://127.0.0.1:28000";
const CORS = { "access-control-allow-origin": "*" };

const ANSWER = {
  question: "Résume les négociations", tier: "T1", intent: "summary", answer: "Réponse gardée.", claims: [], sources: [], events: [],
  removed_claims: [], abstained: false, flow: "research", cache: "exact", computed_at: "2026-12-31T19:55:00Z", data_as_of: "2026-12-30T08:00:00Z",
};

test("health compares the delays with their target and gives the cost of each way of answering", async ({ page }) => {
  await page.goto("/health");
  const table = page.getByTestId("freshness");
  await expect(table.getByText("Publication → collecte")).toBeVisible({ timeout: 60_000 });
  await expect(table.getByText(/en retard|tenu/).first()).toBeVisible();
  await expect(page.getByTestId("cache-metrics")).toContainText("Cache :");
  await page.goto("/admin");
  await expect(page.getByTestId("cache-metrics")).toBeVisible();
});

test("an answer from the cache says when it was computed and can be computed again", async ({ page }) => {
  const asked: { regenerate?: boolean }[] = [];
  let rejected = 0;
  await page.route(`${API}/ask/**`, async (route) => {
    if (route.request().method() === "OPTIONS") return route.fallback();
    if (route.request().url().endsWith("/ask/cache/reject")) {
      rejected += 1;
      return route.fulfill({ json: {}, headers: CORS });
    }
    const body = route.request().postDataJSON() as { regenerate?: boolean };
    asked.push(body);
    const response = body.regenerate ? { ...ANSWER, answer: "Réponse neuve.", cache: null } : ANSWER;
    const events = [["meta", { tier: "T1", intent: "summary", trace_id: null }], ["result", { response }], ["done", {}]];
    return route.fulfill({
      headers: { ...CORS, "content-type": "text/event-stream" },
      body: events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join(""),
    });
  });
  await page.goto("/dashboard");
  await page.keyboard.press("Control+j");
  await page.getByLabel("Votre question").fill("Résume les négociations");
  await page.getByRole("button", { name: "Envoyer" }).click();
  const facts = page.getByTestId("answer-facts");
  await expect(facts.getByText(/depuis le cache · calculé le/)).toBeVisible();
  await expect(facts.getByText(/Données à jour au/)).toBeVisible();
  await facts.getByRole("button", { name: "Recalculer" }).click();
  await expect(page.getByText("Réponse neuve.").first()).toBeVisible();
  await expect(page.getByText(/depuis le cache/)).toHaveCount(0);
  expect(asked.map((a) => a.regenerate)).toEqual([false, true]);
  expect(rejected).toBe(1);
});

test("the translation queue shows both texts and three answers", async ({ page }) => {
  await page.route(`${API}/**`, async (route) => {
    if (["GET", "HEAD", "OPTIONS"].includes(route.request().method())) return route.fallback();
    return route.fulfill({ json: {}, headers: CORS });
  });
  await page.goto("/annotation");
  await page.getByRole("button", { name: /Traduction/ }).first().click();
  for (const name of [/Juste/, /Erreur mineure/, /Faux/]) await expect(page.getByRole("button", { name })).toBeVisible();
});

test("the comparison with VIEWS says that it is replayed and not fair", async ({ page }) => {
  await page.goto("/prospective");
  await expect(page.getByTestId("replayed-notice").first()).toContainText("rejouée, non équitable");
});
