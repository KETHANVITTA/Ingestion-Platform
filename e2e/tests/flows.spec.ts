import { expect, test, type Page } from "@playwright/test";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const run = Date.now().toString(36);
const SOURCE = `E2E supplier ${run}`;
const PRODUCT = `Zyxel Quantum Widget ${run}`;
const GOOD_SKU = `E2E-${run}-1`.toUpperCase();
const BAD_SKU = `E2E-${run}-2`.toUpperCase();

function csvFile(): string {
  const dir = mkdtempSync(join(tmpdir(), "e2e-"));
  const path = join(dir, "products.csv");
  writeFileSync(
    path,
    [
      "Code,Title,Brand,Price",
      `${GOOD_SKU},${PRODUCT},Acme,$25.00`,
      `${GOOD_SKU.replace(/1$/, "3")},Another ${run} Gadget,Acme,"1,200.50"`,
      `${BAD_SKU},Broken price ${run},Acme,not-a-price`,
    ].join("\n") + "\n",
  );
  return path;
}

async function addMapping(page: Page, index: number, field: string, source: string) {
  if (index > 1) await page.getByRole("button", { name: "Add mapping" }).click();
  await page.getByLabel(`Product field ${index}`).selectOption(field);
  await page.getByLabel(`Source field ${index}`).fill(source);
}

test.describe.serial("main user flows", () => {
  test("create a file source with mapping rules and a duplicate policy", async ({ page }) => {
    await page.goto("/sources");
    await page.getByRole("link", { name: "New source" }).click();
    await page.getByLabel("Name", { exact: true }).fill(SOURCE);
    await addMapping(page, 1, "sku", "Code");
    await addMapping(page, 2, "name", "Title");
    await addMapping(page, 3, "brand", "Brand");
    await addMapping(page, 4, "price", "Price");
    await page.getByLabel("When a duplicate is found").selectOption("merge");
    await page.getByRole("button", { name: "Save source" }).click();
    await expect(page).toHaveURL(/\/sources$/);
    await expect(page.getByTestId("source-row").filter({ hasText: SOURCE })).toBeVisible();
  });

  test("the source form explains mistakes before saving", async ({ page }) => {
    await page.goto("/sources/new");
    await page.getByRole("button", { name: "Save source" }).click();
    await expect(page.getByRole("alert")).toContainText("Give the source a name.");
  });

  test("upload a file, watch the job finish, and see the outcome", async ({ page }) => {
    await page.goto("/upload");
    await page.getByLabel("Source").selectOption({ label: `${SOURCE} (duplicates: merge)` });
    await page.getByTestId("file-input").setInputFiles(csvFile());
    await page.getByRole("button", { name: "Upload and process" }).click();
    await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]{36}$/);
    await expect(page.getByTestId("status-pill").first()).toHaveText("completed");
    await expect(page.getByTestId("progress")).toContainText("3 of 3 records");
    await expect(page.getByTestId("ribbon").first()).toHaveAttribute("aria-label", /2 created.*1 rejected/);
  });

  test("a rejected record can be corrected and reprocessed", async ({ page }) => {
    await page.goto("/failures?tab=rejected");
    const row = page.getByTestId("rejected-row").filter({ hasText: BAD_SKU });
    await expect(row).toContainText("not a number");
    await row.getByRole("button", { name: "Fix…" }).click();
    const box = page.getByLabel("Source record (as it arrived)");
    await box.fill((await box.inputValue()).replace("not-a-price", "9.99"));
    await page.getByRole("button", { name: "Save and reprocess" }).click();
    await expect(page.getByTestId("rejected-row").filter({ hasText: BAD_SKU })).toHaveCount(0);
  });

  test("ingested products are searchable with filters, sorting and highlighting", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("search-input").fill(PRODUCT);
    const hit = page.getByTestId("hit").filter({ hasText: PRODUCT });
    await expect(hit).toBeVisible({ timeout: 60_000 }); // indexing is asynchronous
    await expect(hit.locator("mark").first()).toBeVisible();
    await expect(hit).toContainText("$25.00");

    await page.getByTestId("search-input").fill(`${run}`);
    await page.getByLabel("Minimum price").fill("100");
    await page.getByLabel("Sort results").selectOption("price_desc");
    // fuzzy matching may also surface other runs' products on a shared stack, so look for ours specifically
    const ours = page.getByTestId("hit").filter({ hasText: `Another ${run} Gadget` });
    await expect(ours).toHaveCount(1);
    await expect(ours).toContainText("$1,200.50");
    await expect(page.getByTestId("hit").filter({ hasText: PRODUCT })).toHaveCount(0); // $25 is below the min price

    await ours.click();
    await expect(page.getByRole("dialog", { name: "Record" })).toContainText("created");
  });

  test("jobs, failures and dead-letter views load", async ({ page }) => {
    await page.goto("/jobs");
    await expect(page.getByTestId("job-row").first()).toBeVisible();
    await page.goto("/failures");
    await expect(page.getByRole("tab", { name: /Processing failures/ })).toHaveAttribute("aria-selected", "true");
    await page.getByRole("tab", { name: /Dead letter/ }).click();
    await expect(page.getByRole("heading", { name: /^Jobs \(/ })).toBeVisible();
    await expect(page.getByRole("heading", { name: /^Records \(/ })).toBeVisible();
  });

  test("API docs and health are reachable through the proxy", async ({ request }) => {
    expect((await request.get("/healthz")).ok()).toBeTruthy();
    expect((await request.get("/openapi.json")).ok()).toBeTruthy();
    const ready = await request.get("/health/ready");
    expect(await ready.json()).toMatchObject({ status: "ok", postgres: "ok", redis: "ok", opensearch: "ok" });
  });
});
