// Manual browser check (needs Playwright + Chrome): node e2e/player-click.mjs <player.html> <out.png>
// Clicks an element, opens 问这个, sends a quick question, screenshots, prints page errors.
import { chromium } from "playwright";
const file = process.argv[2], out = process.argv[3];
const browser = await chromium.launch({ executablePath: "/usr/bin/google-chrome", args: ["--no-sandbox"] });
const page = await browser.newPage({ viewport: { width: 940, height: 900 } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
await page.goto("file://" + file);
await page.waitForTimeout(800);
await page.click("#pause");
await page.locator(".dot").nth(3).click();           // jump to the last step
await page.waitForTimeout(200);
const svg = await page.locator("#stage svg").boundingBox();
const at = (x, y) => [svg.x + x / 640 * svg.width, svg.y + y / 360 * svg.height];
let [x, y] = at(262, 194);                              // key "13"
await page.mouse.click(x, y);
await page.waitForTimeout(150);
await page.locator("#sel button[data-a=ask]").click();
await page.locator("#ask .chips button").first().click();
await page.locator("#send").click();
await page.waitForTimeout(150);
await page.screenshot({ path: out, fullPage: true });
console.log(JSON.stringify({ errors, selected: await page.locator("#sel .who").textContent(), askout: (await page.locator("#askout").textContent()).slice(0, 80) }));
await browser.close();
