// Converts ../diagrams/*.svg to PNG (needs puppeteer-core and Chrome).
import puppeteer from "/tmp/uitest/node_modules/puppeteer-core/lib/esm/puppeteer/puppeteer-core.js";
import fs from "fs"; const D = new URL("../diagrams/", import.meta.url).pathname;
const b = await puppeteer.launch({ executablePath: "/usr/bin/google-chrome", headless: "new", args: ["--no-sandbox"] }); const p = await b.newPage();
for (const f of fs.readdirSync(D).filter((f) => f.endsWith(".svg"))) { const s = fs.readFileSync(D + f, "utf8"); const [, w, h] = s.match(/viewBox="0 0 (\d+) (\d+)"/).map(Number);
  await p.setViewport({ width: w, height: h, deviceScaleFactor: 2.6 }); await p.setContent(`<style>body{margin:0}svg{display:block}</style>${s}`); await p.screenshot({ path: D + f.replace(".svg", ".png") }); }
await b.close();
