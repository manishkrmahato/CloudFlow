const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");
const fs = require("node:fs");
const url = process.argv[2] || "http://127.0.0.1:58081/";
if (!["127.0.0.1", "localhost", "[::1]"].includes(new URL(url).hostname))
  throw new Error("Use a loopback frontend");
const output = process.argv[3] || "frontend.csv";

(async () => {
  const browser = await chromium.launch();
  const lines = ["viewport,profile,repeat,dom_content_loaded_ms,load_ms,fcp_ms,transfer_bytes"];
  try {
    for (const width of [1440, 390]) {
      for (let run = 1; run <= 5; run++) {
        const context = await browser.newContext({ viewport: { width, height: 900 }, hasTouch: width < 600 });
        try {
          const page = await context.newPage();
          if (width === 390) {
            const cdp = await context.newCDPSession(page);
            await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
            await cdp.send("Network.emulateNetworkConditions", {
              offline: false, latency: 150, downloadThroughput: 200000, uploadThroughput: 100000,
            });
          }
          await page.goto(url, { waitUntil: "load" });
          await page.getByRole("heading", { name: "Sign in to CloudFlow" }).waitFor();
          await page.waitForFunction(() => performance.getEntriesByName("first-contentful-paint").length > 0);
          const sample = await page.evaluate(() => {
            const navigation = performance.getEntriesByType("navigation")[0];
            const bytes = navigation.transferSize + performance.getEntriesByType("resource")
              .reduce((sum, resource) => sum + resource.transferSize, 0);
            return [navigation.domContentLoadedEventEnd, navigation.loadEventEnd,
              performance.getEntriesByName("first-contentful-paint")[0].startTime, bytes];
          });
          lines.push([width, width === 390 ? "simulated_mobile" : "desktop", run, ...sample].join(","));
        } finally { await context.close(); }
      }
    }
    fs.writeFileSync(output, lines.join("\n") + "\n");
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
