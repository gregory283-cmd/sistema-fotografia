const express = require("express");
const {timingSafeEqual, createHash} = require("node:crypto");
const fs = require("node:fs/promises");
const path = require("node:path");
const qrcode = require("qrcode-terminal");
const {Client, LocalAuth} = require("whatsapp-web.js");

const token = process.env.WHATSAPP_FREE_SERVICE_TOKEN;
if (!token || token.length < 32) throw new Error("Configure un token de al menos 32 caracteres.");
const dataPath = process.env.WHATSAPP_DATA_PATH || "/home/node/whatsapp-data";
const journalPath = path.join(dataPath, "deliveries.json");
const delivered = new Map();
const pending = new Map();
let ready = false;
let minuteStart = Date.now();
let minuteCount = 0;
let writeQueue = Promise.resolve();
const client = new Client({
  authStrategy: new LocalAuth({dataPath}),
  puppeteer: {
    executablePath: process.env.CHROMIUM_PATH || "/usr/bin/chromium",
    headless: true,
    args: ["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"]
  }
});
client.on("qr", qr => qrcode.generate(qr, {small: true}));
client.on("ready", () => {ready = true; console.log("WhatsApp conectado.");});
client.on("disconnected", () => {ready = false; console.warn("WhatsApp desconectado.");});
client.on("auth_failure", () => {ready = false; console.warn("Autenticacion WhatsApp fallida.");});

const app = express();
app.disable("x-powered-by");
app.get("/health", (_request, response) => response.status(ready ? 200 : 503).json({ready}));
app.use((request, response, next) => {
  const supplied = Buffer.from(request.get("Authorization") || "");
  const expected = Buffer.from(`Bearer ${token}`);
  if (supplied.length !== expected.length || !timingSafeEqual(supplied, expected)) {
    return response.status(401).json({sent: false});
  }
  next();
});
app.use(express.json({limit: "24kb"}));

async function persistDelivery(key, fingerprint) {
  delivered.set(key, fingerprint);
  writeQueue = writeQueue.then(async () => {
    await fs.writeFile(`${journalPath}.tmp`, JSON.stringify([...delivered]));
    await fs.rename(`${journalPath}.tmp`, journalPath);
  });
  await writeQueue;
}

app.post("/send-message", async (request, response) => {
  const {phone, text, idempotencyKey} = request.body || {};
  if (typeof phone !== "string" || !/^[1-9][0-9]{6,14}$/.test(phone)
      || typeof text !== "string" || !text.trim() || text.length > 8000
      || (idempotencyKey != null && (typeof idempotencyKey !== "string" || idempotencyKey.length > 200))) {
    return response.status(400).json({sent: false});
  }
  const fingerprint = createHash("sha256").update(JSON.stringify([phone, text])).digest("hex");
  const key = idempotencyKey || fingerprint;
  if (delivered.has(key)) {
    return response.status(delivered.get(key) === fingerprint ? 200 : 409)
      .json({sent: delivered.get(key) === fingerprint});
  }
  if (!ready) return response.status(503).json({sent: false});
  if (Date.now() - minuteStart > 60000) {minuteStart = Date.now(); minuteCount = 0;}
  if (++minuteCount > 20) return response.status(429).json({sent: false});
  if (pending.has(key) && pending.get(key).fingerprint !== fingerprint) {
    return response.status(409).json({sent: false});
  }
  if (!pending.has(key)) {
    const job = (async () => {
      const recipient = await client.getNumberId(phone);
      if (!recipient) throw new Error("Destinatario no disponible.");
      await client.sendMessage(recipient._serialized, text);
      await persistDelivery(key, fingerprint);
    })();
    pending.set(key, {fingerprint, job});
  }
  try {
    await pending.get(key).job;
    return response.json({sent: true});
  } catch (_error) {
    return response.status(503).json({sent: false});
  } finally {
    pending.delete(key);
  }
});

async function start() {
  await fs.mkdir(dataPath, {recursive: true});
  try {
    for (const [key, fingerprint] of JSON.parse(await fs.readFile(journalPath, "utf8"))) {
      delivered.set(key, fingerprint);
    }
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  app.listen(3000, "0.0.0.0", () => console.log("Servicio WhatsApp escuchando en 3000."));
  await client.initialize();
}
start().catch(() => {console.error("No se pudo iniciar WhatsApp."); process.exit(1);});
process.on("SIGTERM", async () => {await client.destroy(); process.exit(0);});