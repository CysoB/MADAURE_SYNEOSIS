import { expect, test as base, type Page } from "@playwright/test";

// Pages added in v0.3, on the real API for reads. Every write is intercepted: these tests never
// change the analyst's data and never start a model call.
const API = process.env.E2E_API_URL ?? "http://127.0.0.1:28000";

type Write = { method: string; path: string; body: unknown };

const test = base.extend<{ writes: Write[] }>({
  writes: [
    async ({ page }, use) => {
      const writes: Write[] = [];
      const crashes: string[] = [];
      page.on("pageerror", (error) => crashes.push(error.message));
      await page.route(`${API}/**`, async (route) => {
        const request = route.request();
        if (["GET", "HEAD", "OPTIONS"].includes(request.method())) return route.fallback();
        writes.push({
          method: request.method(),
          path: new URL(request.url()).pathname,
          body: request.postDataJSON(),
        });
        return route.fulfill({
          json: { id: "e2e", alerts: 0 },
          headers: { "access-control-allow-origin": "*" },
        });
      });
      await use(writes);
      expect(crashes, "uncaught errors in the page").toEqual([]);
    },
    { auto: true },
  ],
});

async function read<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`${API}${path}`);
  expect(response.ok(), `${path} answers`).toBe(true);
  return (await response.json()) as T;
}

const panel = (page: Page, title: string) =>
  page.locator("section").filter({ has: page.getByRole("heading", { name: title, exact: true }) });

test("prospective: questions, probabilities and followed indicators", async ({ page, writes }) => {
  const questions = await read<{ title: string }[]>(page, "/forecasts/questions");
  const scenarios = await read<unknown[]>(page, "/scenarios");
  test.skip(!questions.length || !scenarios.length, "no forecast in this database");
  await page.goto("/prospective");

  const asked = panel(page, "Questions suivies");
  await expect(asked.getByRole("listitem")).toHaveCount(Math.min(4, questions.length));
  // Each question states a probability or says that it cannot be forecast.
  await expect(asked.getByRole("listitem").filter({ hasText: /\d+ %|non prévisible/ })).toHaveCount(
    Math.min(4, questions.length),
  );
  if (questions.length > 4) {
    await asked.getByRole("button", { name: /autres questions/ }).click();
    await expect(asked.getByRole("listitem")).toHaveCount(questions.length);
  }

  await expect(page.getByRole("region", { name: "Carte des événements" })).toBeVisible();
  const outlooks = panel(page, "Perspectives");
  await expect(outlooks.getByRole("article").first()).toBeVisible();

  const follow = outlooks.getByRole("button", { name: /Suivre cet indicateur|Indicateur suivi/ });
  await expect(follow.first()).toBeEnabled();
  await follow.first().click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({ method: "POST", body: { indicator_index: 0 } });
  expect(writes[0].path).toMatch(/^\/scenarios\/[^/]+\/watch$/);
});

test("alerts: details, links to the event, severity filter", async ({ page, writes }) => {
  const { items } = await read<{ items: { status: string }[] }>(
    page,
    "/alerts?limit=100&sort=severity",
  );
  test.skip(!items.length, "no open alert in this database");
  await page.goto("/alerts");
  await expect(page.getByText("Sélectionnez une alerte.")).toBeVisible();

  const first = panel(page, "Que s'est-il passé").getByRole("listitem").first();
  await first.getByRole("button").click();
  const details = panel(page, "Pourquoi, et où lire");
  await expect(details.getByText("Gravité", { exact: true })).toBeVisible();
  await expect(
    details.getByText(/Ouvrir la fiche événement|n'est pas reliée à un événement/),
  ).toBeVisible();
  // Opening an unread alert marks it as read, and nothing else.
  const unread = items[0].status === "new";
  await expect.poll(() => writes.length).toBe(unread ? 1 : 0);
  if (unread) expect(writes[0]).toMatchObject({ method: "PATCH", body: { status: "read" } });

  const filtered = page.waitForResponse((r) => r.url().includes("severity=critical"));
  await page.getByRole("combobox").first().selectOption("critical");
  const critical = (await (await filtered).json()) as { items: { severity: string }[] };
  expect(critical.items.every((alert) => alert.severity === "critical")).toBe(true);
  if (!critical.items.length) {
    await expect(page.getByText("Aucune alerte pour ces filtres.")).toBeVisible();
  }
});

test("investigations: a finished one replays with verified claims", async ({ page, writes }) => {
  const { items } = await read<{ items: { id: string; status: string }[] }>(
    page,
    "/investigations",
  );
  const done = items.find((item) => item.status === "done");
  test.skip(!done, "no finished investigation in this database");
  const detail = await read<{
    faithfulness: number | null;
    result: { answer: string; sentences?: { text: string }[]; claims?: unknown[]; removed_claims?: unknown[] };
  }>(page, `/investigations/${done!.id}`);
  await page.goto(`/investigations?id=${done!.id}`);

  const answer = panel(page, "Réponse vérifiée");
  // Since v0.5 the answer is shown sentence by sentence, each with its own status.
  const shown = detail.result.sentences?.length ? detail.result.sentences.map((s) => s.text) : [detail.result.answer];
  for (const text of shown) await expect(answer.getByText(text).first()).toBeVisible();
  if (detail.faithfulness != null) {
    await expect(
      answer.getByText(`fidélité ${(detail.faithfulness * 100).toFixed(0)} %`),
    ).toBeVisible();
  }
  await expect(answer.getByRole("listitem")).toHaveCount(detail.result.claims?.length ?? 0);
  await expect(answer.getByRole("article")).toHaveCount(detail.result.removed_claims?.length ?? 0);
  await expect(panel(page, "Preuves").getByRole("listitem").first()).toBeVisible();
  // Reading asks for stored translations (POST /translations/lookup), and never starts an investigation.
  expect(writes.filter((w) => !w.path.startsWith("/translations/"))).toEqual([]);
});

test("watchlists: list, matches and creation form", async ({ page, writes }) => {
  const lists = await read<{ id: string; name: string }[]>(page, "/watchlists");
  test.skip(!lists.length, "no watchlist in this database");
  await page.goto(`/watchlists?id=${lists[0].id}`);
  const listed = panel(page, "Watchlists");
  await expect(listed.getByRole("listitem")).toHaveCount(lists.length);
  await expect(listed.getByText("Événements retenus par les règles")).toBeVisible();

  const create = page.getByRole("button", { name: "Créer" });
  await expect(create).toBeDisabled(); // a name is required
  await page.getByPlaceholder("Nom", { exact: true }).fill("Test e2e");
  await page.getByPlaceholder("Pays ISO2").fill("dz, ma");
  await create.click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({
    method: "POST",
    path: "/watchlists",
    body: { name: "Test e2e", countries: ["DZ", "MA"], bbox: [-17, 19, 12, 38] },
  });
});

test("map: signal layers are listed and can be turned off", async ({ page }) => {
  const signals = page.waitForResponse((r) => r.url().includes("/map/signals"));
  await page.goto("/map");
  expect((await signals).ok()).toBe(true);
  for (const layer of [
    "Avions (OpenSky)",
    "Navires (AIS)",
    "Connectivité IODA",
    "Détroits (PortWatch)",
  ]) {
    const box = page.getByLabel(layer);
    await expect(box).toBeChecked();
    await box.uncheck();
    await expect(box).not.toBeChecked();
  }
  await expect(page.getByText(/Signaux · \d+ objets · \d+ trajectoires/)).toBeVisible();
});

test("correlations: the kind filter only returns that kind", async ({ page }) => {
  await page.goto("/correlations");
  await expect(page.getByText(/similarité thématique n'est pas une causalité/)).toBeVisible();
  const filtered = page.waitForResponse((r) => r.url().includes("kind=same_coverage"));
  await page.getByRole("button", { name: "même couverture" }).click();
  const { items } = (await (await filtered).json()) as { items: { kind: string }[] };
  expect(items.every((item) => item.kind === "same_coverage")).toBe(true);
  const rows = panel(page, "Corrélations entre domaines").getByRole("listitem");
  await expect(rows).toHaveCount(items.length);
});
