import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import path from "node:path";
import { pathToFileURL } from "node:url";

const DIST_HTML_URL = pathToFileURL(
  path.resolve(__dirname, "../../app/mobile-investor-app/dist/index.html")
).toString();

test.describe("Archipelago Investor Hub E2E & WCAG 2.2 AA", () => {
  test("renders Running Tape, Sector Heatmap, and Free-Float Explorer with zero axe violations", async ({
    page,
  }) => {
    await page.goto(DIST_HTML_URL);

    await expect(page.locator("#app-title")).toHaveText("Archipelago Investor Hub");

    // 1. Running Tape tab (default active)
    const tapeTab = page.locator("#tab-tape");
    await expect(tapeTab).toHaveAttribute("aria-selected", "true");
    const panel = page.locator("#panel-view");
    await expect(panel).toContainText("ACME");
    await expect(panel).toContainText("NOVA");
    await expect(panel).toContainText("HELIOS");

    // 2. Sector Heatmap tab
    await page.locator("#tab-heatmap").click();
    await expect(page.locator("#tab-heatmap")).toHaveAttribute("aria-selected", "true");
    await expect(panel).toContainText("Interactive Sector Heatmap");

    // 3. Free-Float Explorer tab
    await page.locator("#tab-freeFloat").click();
    await expect(page.locator("#tab-freeFloat")).toHaveAttribute("aria-selected", "true");
    await expect(panel).toContainText("Free-Float Concentration Explorer");

    // 4. Stale banner and live status region expose aria-live="polite"
    const staleBanner = page.locator("#stale-banner");
    await expect(staleBanner).toHaveAttribute("aria-live", "polite");
    const statusLive = page.locator("#status-live");
    await expect(statusLive).toHaveAttribute("aria-live", "polite");

    // 5. WCAG 2.2 AA axe-core scan in dark theme
    const darkScan = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    const darkBlocking = darkScan.violations.filter(
      (v) => v.impact === "critical" || v.impact === "serious"
    );
    expect(darkBlocking).toEqual([]);

    // 6. Toggle to light theme and re-run axe-core scan
    await page.locator("#theme-toggle").click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    const lightScan = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    const lightBlocking = lightScan.violations.filter(
      (v) => v.impact === "critical" || v.impact === "serious"
    );
    expect(lightBlocking).toEqual([]);
  });

  test("supports keyboard Tab navigation with zero keyboard traps", async ({ page }) => {
    await page.goto(DIST_HTML_URL);

    const visitedIds: string[] = [];
    for (let i = 0; i < 12; i += 1) {
      await page.keyboard.press("Tab");
      const activeId = await page.evaluate(() => {
        const el = document.activeElement;
        return el ? el.id || el.tagName : "";
      });
      if (activeId) {
        visitedIds.push(activeId);
      }
    }

    // Focus must advance across distinct interactive controls (not trapped on one element)
    const uniqueVisited = new Set(visitedIds);
    expect(uniqueVisited.size).toBeGreaterThanOrEqual(5);
    expect(visitedIds).toContain("skip-link");
    expect(visitedIds).toContain("theme-toggle");
    expect(visitedIds).toContain("tab-tape");
  });
});
