/**
 * Demo-opname van het Werdens FTP-dashboard.
 *
 * Start zijn eigen Chromium (DevTools-protocol via de globale WebSocket van
 * Node 22), doet echte muis- en toetsgebeurtenissen op de pagina en fotografeert
 * het scherm in een lus. Daarna maakt ffmpeg er een MP4 van.
 *
 *   node scripts/neem-demo-op.mjs --basis http://127.0.0.1:8081 --uit docs/video
 *
 * De cursor wordt als klein rond element in de pagina getekend, zodat de kijker
 * de beweging kan volgen; de klikken gaan via Input.dispatchMouseEvent, dus de
 * handlers van de app zelf lopen.
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";

const argumenten = Object.fromEntries(
  process.argv.slice(2).map((a, i, alle) => (a.startsWith("--") ? [a.slice(2), alle[i + 1]] : null)).filter(Boolean)
);
const BASIS = argumenten.basis || "http://127.0.0.1:8081";
const UIT = argumenten.uit || "docs/video";
const WACHTWOORD = argumenten.wachtwoord || "demo-wachtwoord";
const FRAMES = "/tmp/werdens-ftp-frames";
const BREEDTE = 1440, HOOGTE = 900;

const HOME = os.homedir();
const chromePad = fs.readdirSync(path.join(HOME, ".hermes/tools"))
  .filter((n) => n.startsWith("chromium-"))
  .sort()
  .map((n) => path.join(HOME, ".hermes/tools", n, "chrome-linux64/chrome"))
  .filter((p) => fs.existsSync(p))
  .pop();

const profiel = "/tmp/werdens-ftp-opname-profiel";
fs.rmSync(profiel, { recursive: true, force: true });
fs.rmSync(FRAMES, { recursive: true, force: true });
fs.mkdirSync(FRAMES, { recursive: true });
fs.mkdirSync(UIT, { recursive: true });

const omgeving = {
  ...process.env,
  LD_LIBRARY_PATH: [
    path.join(HOME, ".local/lib"),
    path.join(HOME, ".local/chromelibs/usr/lib/x86_64-linux-gnu"),
    process.env.LD_LIBRARY_PATH || "",
  ].join(":"),
  FONTCONFIG_FILE: path.join(HOME, ".local/fontconfig/fonts.conf"),
};

const chrome = spawn(chromePad, [
  "--headless=new", "--remote-debugging-port=0", "--remote-allow-origins=*",
  `--user-data-dir=${profiel}`, "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
  `--window-size=${BREEDTE},${HOOGTE}`, "--hide-scrollbars", "about:blank",
], { env: omgeving, stdio: "ignore" });

function leesPoort() {
  const bestand = path.join(profiel, "DevToolsActivePort");
  const begin = Date.now();
  while (Date.now() - begin < 15000) {
    if (fs.existsSync(bestand)) {
      const inhoud = fs.readFileSync(bestand, "utf8").split("\n");
      if (inhoud[0]) return Number(inhoud[0].trim());
    }
    spawnSyncSlaap(100);
  }
  throw new Error("Geen DevToolsActivePort");
}
function spawnSyncSlaap(ms) { const t = Date.now(); while (Date.now() - t < ms); }

const poort = leesPoort();

async function nieuweTab() {
  const antwoord = await fetch(`http://127.0.0.1:${poort}/json/new?about:blank`, { method: "PUT" });
  return (await antwoord.json()).webSocketDebuggerUrl;
}

const wsUrl = await nieuweTab();
const ws = new WebSocket(wsUrl);
await new Promise((af, fout) => { ws.onopen = af; ws.onerror = fout; });

let nummer = 0;
const wachtenden = new Map();
ws.onmessage = (bericht) => {
  const gegevens = JSON.parse(bericht.data);
  if (gegevens.id && wachtenden.has(gegevens.id)) {
    const { af, fout } = wachtenden.get(gegevens.id);
    wachtenden.delete(gegevens.id);
    gegevens.error ? fout(new Error(JSON.stringify(gegevens.error))) : af(gegevens.result || {});
  }
};

function stuur(methode, params = {}) {
  nummer += 1;
  const id = nummer;
  return new Promise((af, fout) => {
    wachtenden.set(id, { af, fout });
    ws.send(JSON.stringify({ id, method: methode, params }));
    setTimeout(() => {
      if (wachtenden.has(id)) { wachtenden.delete(id); fout(new Error(`CDP ${methode} antwoordde niet`)); }
    }, 15000);
  });
}
const slaap = (ms) => new Promise((af) => setTimeout(af, ms));
async function js(uitdrukking) {
  const uit = await stuur("Runtime.evaluate", { expression: uitdrukking, returnByValue: true, awaitPromise: true });
  return uit.result?.value;
}

// --- cursor in de pagina ------------------------------------------------------
const CURSOR = `(() => {
  if (document.getElementById('__cursor')) return;
  const c = document.createElement('div');
  c.id = '__cursor';
  c.style.cssText = 'position:fixed;left:-40px;top:-40px;width:16px;height:16px;border-radius:50%;'
    + 'background:rgba(30,115,190,.85);box-shadow:0 0 0 5px rgba(46,163,242,.28);'
    + 'pointer-events:none;z-index:99999;transition:left .18s ease-out,top .18s ease-out';
  document.body.appendChild(c);
})()`;
async function cursorNaar(x, y) {
  await js(`(() => { const c = document.getElementById('__cursor'); if (c) { c.style.left = '${x - 8}px'; c.style.top = '${y - 8}px'; } })()`);
  await slaap(220);
}
async function midden(selector) {
  return js(`(() => { const e = document.querySelector(${JSON.stringify(selector)}); if (!e) return null;
    const b = e.getBoundingClientRect(); return {x: b.left + b.width/2, y: b.top + b.height/2}; })()`);
}
async function klik(selector, na = 1300) {
  const m = await midden(selector);
  if (!m) { console.log("  geen doelwit:", selector); return false; }
  await cursorNaar(m.x, m.y);
  await stuur("Input.dispatchMouseEvent", { type: "mousePressed", x: m.x, y: m.y, button: "left", clickCount: 1 });
  await slaap(70);
  await stuur("Input.dispatchMouseEvent", { type: "mouseReleased", x: m.x, y: m.y, button: "left", clickCount: 1 });
  await slaap(na);
  return true;
}
async function typ(selector, tekst) {
  await klik(selector, 350);
  await stuur("Input.insertText", { text: tekst });
  await slaap(500);
}
async function scroll(px, na = 900) {
  await stuur("Input.dispatchMouseEvent", { type: "mouseWheel", x: BREEDTE / 2, y: HOOGTE / 2, deltaX: 0, deltaY: px });
  await slaap(na);
}

// --- framelus -----------------------------------------------------------------
let opnemen = false, framenummer = 0;
const tijdstempels = [];
async function framelus() {
  while (opnemen) {
    const begin = Date.now();
    try {
      const uit = await stuur("Page.captureScreenshot", { format: "jpeg", quality: 82, fromSurface: true });
      const naam = String(framenummer).padStart(5, "0");
      fs.writeFileSync(path.join(FRAMES, `${naam}.jpg`), Buffer.from(uit.data, "base64"));
      tijdstempels.push(begin);
      framenummer += 1;
    } catch (fout) {
      console.log("  frame overgeslagen:", fout.message);
    }
    await slaap(Math.max(0, 105 - (Date.now() - begin)));
  }
}

// --- het script van de opname -------------------------------------------------
await stuur("Page.enable");
await stuur("Runtime.enable");
await stuur("Emulation.setDeviceMetricsOverride", { width: BREEDTE, height: HOOGTE, deviceScaleFactor: 1, mobile: false });
await stuur("Page.navigate", { url: BASIS + "/" });
await slaap(2500);
await js(CURSOR);

const titel = await js("document.title");
if (titel !== "Werdens FTP") throw new Error("verkeerde pagina: " + titel);
console.log("pagina ok:", titel);

opnemen = true;
const lus = framelus();

console.log("1. inloggen");
await typ("#ww", WACHTWOORD);
await klik("#loginKnop", 2000);
await scroll(220);
await scroll(-220);
await slaap(700);

console.log("2. accounts");
await klik('#tabs button[data-tab="accounts"]');
await slaap(900);
await klik('[data-uitnodiging="leverancier-jan"]', 2000);
// De laatste knop in de voet is "Sluiten": de eerste is "Kopiëren" en laat de
// dialoog staan, waarna de rest van de opname achter een modal verdwijnt.
await klik("#dlgVoet button:last-child", 1000);
if (await js("document.getElementById('dialoog').open")) {
  throw new Error("de dialoog bleef openstaan");
}
await slaap(400);

console.log("3. bestanden");
await klik('#tabs button[data-tab="bestanden"]');
await slaap(900);
const inMap = await klik('[data-map="/studio-hilversum"]', 1600);
if (!inMap) throw new Error("de map studio-hilversum was niet in beeld");
await klik('[data-kruimel="/"]', 1300);

console.log("4. logboek");
await klik('#tabs button[data-tab="logboek"]');
await slaap(1000);
await scroll(300);
await scroll(-300);

console.log("5. instellingen");
await klik('#tabs button[data-tab="instellingen"]');
await slaap(800);
await scroll(560);
await scroll(-560);

console.log("6. terug naar overzicht");
await klik('#tabs button[data-tab="overzicht"]');
await slaap(1400);

opnemen = false;
await lus;
ws.close();
chrome.kill();

console.log(`opname klaar: ${framenummer} frames`);

// --- ffmpeg -------------------------------------------------------------------
const concat = [];
for (let i = 0; i < tijdstempels.length; i += 1) {
  const duur = i + 1 < tijdstempels.length
    ? Math.min(2, Math.max(0.02, (tijdstempels[i + 1] - tijdstempels[i]) / 1000))
    : 0.5;
  concat.push(`file '${path.join(FRAMES, String(i).padStart(5, "0") + ".jpg")}'`);
  concat.push(`duration ${duur.toFixed(3)}`);
}
concat.push(`file '${path.join(FRAMES, String(tijdstempels.length - 1).padStart(5, "0") + ".jpg")}'`);
const concatPad = path.join(FRAMES, "frames.txt");
fs.writeFileSync(concatPad, concat.join("\n") + "\n");

const uitPad = path.join(UIT, "werdens-ftp-demo.mp4");
const ff = spawn("ffmpeg", [
  "-y", "-f", "concat", "-safe", "0", "-i", concatPad,
  "-vf", `scale=${BREEDTE}:${HOOGTE}:flags=lanczos,fps=12`,
  "-c:v", "libx264", "-preset", "slow", "-crf", "22", "-pix_fmt", "yuv420p",
  "-movflags", "+faststart", uitPad,
], { stdio: "inherit" });
await new Promise((af) => ff.on("exit", af));
console.log("video:", uitPad);