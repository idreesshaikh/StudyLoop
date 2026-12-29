// node png.mjs <playwright-core index.mjs> <svg> <size> <out.png> [<svg> <size> <out.png> ...]
const [,, core, ...jobs] = process.argv;
const { chromium } = await import(core);
const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ deviceScaleFactor: 1 });
for (let i = 0; i < jobs.length; i += 3) {
  const [svg, size, out] = [jobs[i], +jobs[i + 1], jobs[i + 2]];
  await page.setViewportSize({ width: size, height: size });
  await page.goto(`file://${svg}`);  // an SVG without width and height fills the viewport
  await page.screenshot({ path: out, omitBackground: true });
}
await browser.close();
