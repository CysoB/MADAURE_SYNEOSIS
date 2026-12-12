import { expect, test } from "@playwright/test";

test("command center, map, event sheet, streamed question", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("Documents collectés")).toBeVisible();
  await expect(page.getByRole("region", { name: "Carte des événements" })).toBeVisible();

  await page.getByRole("link", { name: /Carte et chronologie/ }).click();
  await expect(page).toHaveURL(/\/map/);
  await expect(page.getByText("Couches")).toBeVisible();

  await page.goto("/events");
  const first = page.getByRole("listitem").first();
  await expect(first).toBeVisible();
  await first.click();
  await expect(page.getByLabel("Fiche d'événement")).toBeVisible();
  await expect(page.getByText(/Sources par origine/)).toBeVisible();

  await page.keyboard.press("Control+j");
  await page.getByLabel("Votre question").fill("Que se passe-t-il en Algérie ces derniers jours ?");
  await page.getByRole("button", { name: /Envoyer/ }).click();
  await expect(page.getByText(/Assertions citées|Abstention/).first()).toBeVisible({ timeout: 60_000 });
});
