import { useSyncExternalStore, type CSSProperties, type ReactNode } from "react";

// Эмодзи в стиле iPhone: картинки из набора портала (/emoji/<код>.png), собираются при сборке
// (scripts/emoji.mjs). Пока список не загружен или эмодзи нет в наборе — показывается обычный символ.

const V = "15.0.1-2"; // версия набора: меняется — браузер берёт новые списки
const strip = (s: string) => s.replace(/\uFE0F/g, "");
let table: Map<string, string> | null = null; // эмодзи без FE0F -> имя картинки
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();

export function loadEmoji(): Promise<void> {
  loading ??= fetch(`/emoji/index.json?v=${V}`)
    .then((r) => (r.ok ? r.json() : []))
    .then((list: string[]) => {
      table = new Map(list.map((u) => [strip(u.split("-").map((h) => String.fromCodePoint(parseInt(h, 16))).join("")), u]));
      listeners.forEach((l) => l());
    })
    .catch(() => {});
  return loading;
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};
const useEmojiTable = () => useSyncExternalStore(subscribe, () => table);

let data: Promise<unknown> | null = null;
/** Полные данные клавиатуры эмодзи (категории, русские названия) — грузятся при первом открытии. */
export const emojiData = () => (data ??= fetch(`/emoji/data.json?v=${V}`).then((r) => r.json()));

// флаги, клавиши 0–9 #*, эмодзи с оттенком кожи, составные (через ZWJ) и флаги регионов
const EMOJI_RE = new RegExp(
  "\\p{Regional_Indicator}{2}|[#*0-9]\\uFE0F?\\u20E3|" +
  "\\p{Extended_Pictographic}\\uFE0F?\\p{Emoji_Modifier}?(?:\\u200D\\p{Extended_Pictographic}\\uFE0F?\\p{Emoji_Modifier}?)*" +
  "(?:[\\u{E0020}-\\u{E007E}]+\\u{E007F})?",
  "gu",
);
const PRESENTATION = /^\p{Emoji_Presentation}/u;

function emojiUrl(native: string): string | null {
  // символы вроде © ™ ↔ без FE0F остаются текстом, как на iPhone
  if (native.length === 1 && !PRESENTATION.test(native)) return null;
  const u = table?.get(strip(native));
  return u ? `/emoji/${u}.png` : null;
}

function emojify(text: string): ReactNode[] {
  if (!table) return [text];
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(EMOJI_RE)) {
    const src = emojiUrl(m[0]);
    if (!src) continue;
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(<img key={m.index} className="emoji" src={src} alt={m[0]} draggable={false} />);
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** Текст, в котором эмодзи показаны картинками iPhone. */
export function Emojify({ text }: { text: string }) {
  useEmojiTable();
  return <>{emojify(text)}</>;
}

/** Одно эмодзи заданного размера (иконки топиков, аватарки, реакции). */
export function Emoji({ e, size, style }: { e: string; size?: number; style?: CSSProperties }) {
  useEmojiTable();
  const src = emojiUrl(e);
  if (!src) return <span className="emoji-native" style={{ fontSize: size ? size * 0.88 : undefined, ...style }}>{e}</span>;
  return <img className="emoji" src={src} alt={e} draggable={false} style={size ? { width: size, height: size, ...style } : style} />;
}

/** Сколько эмодзи в сообщении, если оно состоит только из них (до трёх — показываем крупно). */
export function onlyEmoji(text: string): number {
  const t = text.replace(/\s/g, "");
  if (!t || t.length > 30) return 0;
  const ms = [...t.matchAll(EMOJI_RE)].map((m) => m[0]);
  return ms.join("") === t ? ms.length : 0;
}
