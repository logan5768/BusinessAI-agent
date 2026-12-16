// Разметка сообщений (как в мессенджерах): **жирный**, *курсив*, ~~зачёркнутый~~, `код`, ```блок кода```,
// [текст](ссылка), # заголовок, - список, 1. список, > цитата. Сырой HTML не поддерживается — React всё экранирует,
// ссылки — только http(s) и источники в портале: [текст](#m123) — сообщение, [текст](#a45) — файл.
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { Emojify } from "./emoji";

const URL_RE = /(https?:\/\/[^\s<]+[^\s<.,:;"')\]!?])/g;

// порядок важен: код и ссылки раньше выделений, чтобы внутри них ничего не размечалось
const INLINE = new RegExp(
  [
    "`([^`\\n]+)`",                                               // 1 код
    "\\[([^\\]\\n]+)\\]\\((https?:\\/\\/[^)\\s]+|#[ma]\\d+)\\)",  // 2,3 ссылка; #m123 / #a45 — источник в портале
    "\\*\\*(?=\\S)([^\\n]*?\\S)\\*\\*",                           // 4 жирный
    "__(?=\\S)([^\\n]*?\\S)__",                                   // 5 жирный
    "~~(?=\\S)([^\\n]*?\\S)~~",                                   // 6 зачёркнутый
    "(?<![\\w*])\\*(?=[^\\s*])([^\\n*]*?[^\\s*])\\*(?![\\w*])",   // 7 курсив *…*
    "(?<![\\w_])_(?=[^\\s_])([^\\n_]*?[^\\s_])_(?![\\w_])",       // 8 курсив _…_ (не трогает snake_case)
  ].join("|"),
  "g",
);

function links(text: string, key: string): ReactNode[] {
  return text.split(URL_RE).map((part, i) =>
    i % 2 ? <a key={`${key}u${i}`} href={part} target="_blank" rel="noreferrer noopener">{part}</a>
          : part && <Emojify key={`${key}t${i}`} text={part} />,
  );
}

function inline(text: string, key = "i"): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let n = 0;
  for (const m of text.matchAll(INLINE)) {
    const at = m.index ?? 0;
    if (at > last) out.push(...links(text.slice(last, at), `${key}${n++}`));
    const k = `${key}m${n++}`;
    if (m[1] !== undefined) out.push(<code key={k}>{m[1]}</code>);
    else if (m[2] !== undefined && m[3].startsWith("#"))   // источник в портале: сообщение или файл — открыть, если есть доступ
      out.push(<Link key={k} className="src-link" to={`/go/${m[3][1]}/${m[3].slice(2)}`}>{inline(m[2], k)}</Link>);
    else if (m[2] !== undefined) out.push(<a key={k} href={m[3]} target="_blank" rel="noreferrer noopener">{inline(m[2], k)}</a>);
    else if (m[4] !== undefined || m[5] !== undefined) out.push(<b key={k}>{inline(m[4] ?? m[5], k)}</b>);
    else if (m[6] !== undefined) out.push(<s key={k}>{inline(m[6], k)}</s>);
    else out.push(<i key={k}>{inline(m[7] ?? m[8], k)}</i>);
    last = at + m[0].length;
  }
  if (last < text.length) out.push(...links(text.slice(last), `${key}${n}`));
  return out;
}

/** Текст сообщения с разметкой. Переносы строк сохраняются (у контейнера white-space: pre-wrap). */
export function Markdown({ text }: { text: string }) {
  const lines = text.split("\n");
  const out: ReactNode[] = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const nl = i < lines.length - 1 ? "\n" : "";
    if (line.trimStart().startsWith("```")) {   // блок кода до закрывающих ```
      const body: string[] = [];
      let j = i + 1;
      while (j < lines.length && !lines[j].trimStart().startsWith("```")) body.push(lines[j++]);
      if (j < lines.length) {
        out.push(<pre key={i} className="md-pre">{body.join("\n")}</pre>);
        i = j;
        continue;
      }
    }
    let m: RegExpMatchArray | null;
    if ((m = line.match(/^#{1,6}\s+(.*)$/))) out.push(<b key={i} className="md-h">{inline(m[1], `h${i}`)}</b>, nl);
    else if ((m = line.match(/^>\s?(.*)$/))) out.push(<span key={i} className="md-quote">{inline(m[1], `q${i}`)}</span>, nl);
    else if ((m = line.match(/^(\s*)[-*+]\s+(.*)$/))) out.push(<span key={i}>{m[1]}• {inline(m[2], `l${i}`)}</span>, nl);
    else out.push(<span key={i}>{inline(line, `p${i}`)}</span>, nl);
  }
  return <>{out}</>;
}

/** Без разметки — для превью в списке чатов и цитат. */
export function plain(text: string): string {
  return (text || "")
    .replace(/```/g, "")
    .replace(/`([^`\n]+)`/g, "$1")
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+|#[ma]\d+)\)/g, "$1")
    .replace(/\*\*(?=\S)([^\n]*?\S)\*\*|__(?=\S)([^\n]*?\S)__|~~(?=\S)([^\n]*?\S)~~/g, (_, a, b, c) => a ?? b ?? c)
    .replace(/(?<![\w*])\*(?=[^\s*])([^\n*]*?[^\s*])\*(?![\w*])/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/^>\s?/gm, "");
}
