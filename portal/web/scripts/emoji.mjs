// Набор эмодзи для портала: картинки в стиле iPhone (emoji-datasource-apple) и данные для
// клавиатуры эмодзи (emoji-mart) с русскими названиями и словами для поиска (emojibase-data, CLDR).
// Запускается после сборки: node scripts/emoji.mjs dist/emoji
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const out = path.resolve(process.argv[2] || "dist/emoji");
const data = require("@emoji-mart/data/sets/15/apple.json");
const ru = require("emojibase-data/ru/compact.json");
const images = path.join(path.dirname(require.resolve("emoji-datasource-apple/package.json")), "img/apple/64");

const norm = (hex) => hex.toLowerCase().split("-").filter((c) => c !== "fe0f").join("-");
const names = new Map();
for (const e of ru) {
  names.set(norm(e.hexcode), e);
  for (const s of e.skins || []) names.set(norm(s.hexcode), s);
}

fs.rmSync(out, { recursive: true, force: true });
fs.mkdirSync(out, { recursive: true });
let copied = 0;
const dropped = new Set();
for (const [id, e] of Object.entries(data.emojis)) {
  e.skins = e.skins.filter((s) => {
    const file = path.join(images, `${s.unified}.png`);
    if (!fs.existsSync(file)) return false;
    fs.copyFileSync(file, path.join(out, `${s.unified}.png`));
    copied++;
    return true;
  });
  if (!e.skins.length) {
    dropped.add(id);
    delete data.emojis[id];
    continue;
  }
  const r = names.get(norm(e.skins[0].unified));
  if (r) {
    const words = r.label.split(/[\s:,«»"]+/).filter((w) => w.length > 1);
    e.name = r.label[0].toUpperCase() + r.label.slice(1);
    e.keywords = [...new Set([...(r.tags || []), ...words, ...e.keywords])];
  }
}
for (const c of data.categories) c.emojis = c.emojis.filter((id) => !dropped.has(id));
// клавиатура рисует эмодзи из одного листа-спрайта (координаты x, y в data.json)
fs.copyFileSync(path.join(images, "../sheets-256/64.png"), path.join(out, "sheet-64.png"));
fs.writeFileSync(path.join(out, "data.json"), JSON.stringify(data));
// короткий список для показа эмодзи картинками в тексте сообщений
const unified = Object.values(data.emojis).flatMap((e) => e.skins.map((s) => s.unified));
fs.writeFileSync(path.join(out, "index.json"), JSON.stringify(unified));
console.log(`emoji: ${copied} images, ${Object.keys(data.emojis).length} emoji, ${dropped.size} without image`);
