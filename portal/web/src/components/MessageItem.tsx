import { memo, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../api";
import { useStore } from "../store";
import type { Attachment, Message } from "../types";
import { colorFor, duration, fileSize, time } from "../util";
import { Check, Checks, Download, FileIcon, Pause, Play, ThumbDown, ThumbUp } from "./Icons";
import { Emoji, Emojify, onlyEmoji } from "../emoji";
import { Markdown, plain } from "../markdown";
import DocViewer, { canPreview } from "./DocViewer";
import { UserTags, useTagColor } from "./Tags";
import { Avatar, toast, useLongPress } from "./ui";

function Stamp({ m, out, read, overlay }: { m: Message; out: boolean; read: boolean; overlay?: boolean }) {
  return (
    <span className={`stamp ${overlay ? "on-media" : ""}`}>
      {m.edited_at && "изм. "}
      {time(m.created_at)}
      {out && (m.pending ? "⏳" : read ? <Checks /> : <Check />)}
    </span>
  );
}

function Photos({ items, onOpen }: { items: Attachment[]; onOpen: (a: Attachment) => void }) {
  return (
    <div className={`photos n${Math.min(items.length, 10)}`}>
      {items.map((a) => (
        <div className="cell" key={a.id} onClick={() => onOpen(a)}
             style={items.length === 1 && a.width && a.height ? { aspectRatio: `${a.width} / ${a.height}` } : undefined}>
          {a.kind === "video" && !a.thumb_url ? (
            <video src={a.url} preload="metadata" muted playsInline />
          ) : (
            <img src={a.thumb_url || a.url} alt="" loading="lazy" />
          )}
          {a.kind === "video" && <span className="play"><Play width={22} /></span>}
        </div>
      ))}
    </div>
  );
}

function FileCard({ a }: { a: Attachment }) {
  const [open, setOpen] = useState(false);
  const view = canPreview(a);
  const ext = (a.filename.split(".").pop() || "").toUpperCase().slice(0, 4);
  return (
    <>
      <a className="file" href={`${a.url}?download=1`} download={a.filename}
         onClick={(e) => { if (view) { e.preventDefault(); setOpen(true); } }}>
        <span className={`ficon ${ext.toLowerCase()}`}>{ext && ext.length <= 4 ? <b>{ext}</b> : <FileIcon width={22} />}</span>
        <span className="finfo"><b>{a.filename}</b>
          <small>{fileSize(a.size)} · {view ? "открыть" : <><Download width={12} /> скачать</>}</small></span>
      </a>
      {open && <DocViewer a={a} onClose={() => setOpen(false)} />}
    </>
  );
}

function Voice({ a, seed }: { a: Attachment; seed: number }) {
  const audio = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [pos, setPos] = useState(0);
  const [dur, setDur] = useState(a.duration || 0);
  const bars = useRef(Array.from({ length: 32 }, (_, i) => 20 + ((Math.sin(seed * 7 + i * 1.7) + 1) * 40) % 80));
  useEffect(() => {
    const el = audio.current;
    if (!el) return;
    const tick = () => setPos(el.currentTime);
    const meta = () => Number.isFinite(el.duration) && setDur(el.duration);
    const end = () => { setPlaying(false); setPos(0); };
    el.addEventListener("timeupdate", tick);
    el.addEventListener("loadedmetadata", meta);
    el.addEventListener("ended", end);
    return () => {
      el.removeEventListener("timeupdate", tick);
      el.removeEventListener("loadedmetadata", meta);
      el.removeEventListener("ended", end);
    };
  }, []);
  const toggle = () => {
    const el = audio.current!;
    if (playing) el.pause();
    else el.play().catch(() => toast("Не удалось воспроизвести"));
    setPlaying(!playing);
  };
  const frac = dur ? pos / dur : 0;
  return (
    <div className="voice">
      <audio ref={audio} src={a.url} preload="metadata" />
      <button className="pbtn" onClick={toggle}>{playing ? <Pause width={20} /> : <Play width={20} />}</button>
      <div className="wave" onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        if (audio.current && dur) audio.current.currentTime = ((e.clientX - r.left) / r.width) * dur;
      }}>
        {bars.current.map((h, i) => <i key={i} className={i / bars.current.length < frac ? "on" : ""} style={{ height: `${h}%` }} />)}
      </div>
      <small>{duration(playing || pos ? pos : dur)}</small>
    </div>
  );
}

function PollView({ m }: { m: Message }) {
  const p = m.poll!;
  const voted = p.my.length > 0;
  const [sel, setSel] = useState<number[]>([]);
  const showResults = voted || p.closed;
  async function vote(options: number[]) {
    try {
      const r = await api.post<Message>(`/api/messages/${m.id}/vote`, { options });
      useStore.getState().upsertMessage(r);
      setSel([]);
    } catch (e) {
      toast((e as Error).message);
    }
  }
  const pick = (i: number) => {
    if (showResults) return;
    if (!p.multiple) vote([i]);
    else setSel((s) => (s.includes(i) ? s.filter((x) => x !== i) : [...s, i]));
  };
  return (
    <div className="poll">
      <div className="q">{p.question}</div>
      <div className="kind">{p.closed ? "Опрос завершён" : p.anonymous ? "Анонимный опрос" : "Опрос"}{p.multiple ? " · несколько ответов" : ""}</div>
      {p.options.map((o, i) => {
        const pct = p.total_voters ? Math.round((o.count / p.total_voters) * 100) : 0;
        return (
          <div key={i}>
            <button className="opt" onClick={() => pick(i)}>
              <span className="lbl">
                {showResults ? <span className="pct">{pct}%</span>
                  : <span className={`chk ${sel.includes(i) ? "on" : ""}`}>{sel.includes(i) && <Check width={14} />}</span>}
                <span>{o.text}</span>
                {p.my.includes(i) && <Check width={16} style={{ color: "var(--accent)" }} />}
              </span>
              {showResults && <div className="bar" style={{ width: `${Math.max(pct, 1)}%` }} />}
            </button>
            {showResults && o.voters && o.voters.length > 0 && <div className="voters">{o.voters.join(", ")}</div>}
          </div>
        );
      })}
      <div className="foot">
        <span>{p.total_voters ? `Проголосовали: ${p.total_voters}` : "Пока нет голосов"}</span>
        {!p.closed && p.multiple && !voted && sel.length > 0 && <button className="btn flat" onClick={() => vote(sel)}>Голосовать</button>}
        {!p.closed && voted && <button className="btn flat" onClick={() => vote([])}>Отменить голос</button>}
      </div>
    </div>
  );
}

const CLOSED_KEY = "hints-closed";
function closedHints(): number[] {
  try { return JSON.parse(localStorage.getItem(CLOSED_KEY) || "[]"); } catch { return []; }
}

/** Подсказка Кота к вопросу коллеги: маленькая карточка под сообщением, закрывается крестиком. */
function Hint({ m, group, out }: { m: Message; group: boolean; out: boolean }) {
  const hint = (m.extra as { hint?: { text: string; by: string; level?: number } } | null)?.hint;
  const [closed, setClosed] = useState(() => closedHints().includes(m.id));
  if (!hint || closed || m.kind === "deleted") return null;
  function close() {
    setClosed(true);
    try { localStorage.setItem(CLOSED_KEY, JSON.stringify([...closedHints(), m.id].slice(-300))); } catch { /* без памяти */ }
  }
  return (
    <div className={`hint-row ${out ? "out" : ""} ${group && !out ? "with-avatar" : ""}`}>
      <div className="kot-hint">
        <div className="kot-hint-head">
          <KotLabel level={hint.level} name={hint.by} note="подсказка" />
          <button aria-label="Закрыть подсказку" onClick={close}>×</button>
        </div>
        <div className="kot-hint-text"><Markdown text={hint.text} /></div>
      </div>
    </div>
  );
}

interface Offer {
  for: number; question: string; text: string; targets: { id: number; name: string }[];
  any_of?: boolean; on_online?: boolean; due_at?: string | null; status: "new" | "accepted" | "declined";
  by: string; level?: number;
}

/** Предложение помощника автору поручения: «Напомнить Ире или Бечиной, когда появятся?» — видит только автор
 *  (сервер не отдаёт его остальным). Карточка в стиле подсказки, кнопки «Напомнить» / «Не надо». */
function OfferCard({ m, group, out }: { m: Message; group: boolean; out: boolean }) {
  const offer = (m.extra as { offer?: Offer } | null)?.offer;
  const [busy, setBusy] = useState(false);
  if (!offer || offer.status === "declined" || m.kind === "deleted") return null;
  async function answer(accept: boolean) {
    setBusy(true);
    try {
      await api.post(`/api/reminders/offers/${m.id}`, { accept });
    } catch (e) {
      toast((e as Error).message);
    }
    setBusy(false);
  }
  const names = offer.targets.map((t) => t.name).join(offer.any_of ? " или " : " и ");
  const when = offer.on_online ? "когда появится в портале"
    : offer.due_at ? new Date(offer.due_at).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
  return (
    <div className={`hint-row ${out ? "out" : ""} ${group && !out ? "with-avatar" : ""}`}>
      <div className="kot-hint offer">
        <div className="kot-hint-head"><KotLabel level={offer.level} name={offer.by} note="подсказка" /></div>
        {offer.status === "accepted" ? (
          <div className="kot-hint-text">⏰ Напомню {names} — {when}: «{offer.text}»</div>
        ) : (
          <>
            <div className="kot-hint-text">{offer.question}<div className="offer-text">«{offer.text}»</div></div>
            <div className="offer-actions">
              <button className="primary" disabled={busy} onClick={() => answer(true)}>Напомнить</button>
              <button disabled={busy} onClick={() => answer(false)}>Не надо</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

interface Props {
  m: Message;
  out: boolean;
  group: boolean;          // групповой чат: аватары и имена
  first: boolean;          // первое в блоке подряд идущих от одного человека — имя с тегом
  tail: boolean;           // последнее в блоке — аватар и хвостик
  read: boolean;
  highlight: boolean;
  onMenu: (m: Message, x: number, y: number) => void;
  onOpenMedia: (a: Attachment, all: Attachment[]) => void;
  onQuote: (id: number) => void;
}

/** Подпись помощника — одна на весь портал: его эмодзи (как на аватаре) и имя, синим; note — «подсказка». */
function KotLabel({ level, name, note }: { level?: number | null; name: string; note?: string }) {
  const emoji = useStore((s) => s.company?.assistants?.[String(level || 1)]?.emoji);
  return <span className="kot-label"><span className="kot-emoji">{emoji || "🐱"}</span>{name}{note && <span className="kot-note"> · {note}</span>}</span>;
}

// Нажатие на имя или аватар автора в группе — личный чат с ним (как в Telegram).
function useOpenDm() {
  const nav = useNavigate();
  return async (userId: number) => {
    try {
      const r = await api.post<{ chat_id: number }>(`/api/dm/${userId}`);
      await useStore.getState().loadChats();
      nav(`/chat/${r.chat_id}`);
    } catch (e) {
      toast((e as Error).message);
    }
  };
}

function MessageItem({ m, out, group, first, tail, read, highlight, onMenu, onOpenMedia, onQuote }: Props) {
  const openDm = useOpenDm();
  const nav = useNavigate();
  const me = useStore((s) => s.me);
  const press = useLongPress((x, y) => onMenu(m, x, y));
  const tagColor = useTagColor();
  const showSender = group && first;

  if (m.kind === "service") return <div className="service">{m.text}</div>;

  const media = m.attachments.filter((a) => a.kind === "photo" || a.kind === "video");
  const files = m.attachments.filter((a) => a.kind === "file");
  const voices = m.attachments.filter((a) => a.kind === "voice");
  const jumbo = m.kind === "text" && !m.reply_to && !m.forward ? onlyEmoji(m.text) : 0;
  const mediaOnly = media.length > 0 && !m.text && !files.length && !voices.length && !m.reply_to && !m.forward;
  const deleted = m.kind === "deleted";
  // сообщение, которое по просьбе отправителя подготовил и отправил ИИ помощник — не скрываем этого
  const via = (m.extra as { via?: {
    name: string; level?: number;
    basis?: { quote: string; source: string; link?: { chat_id: number; topic_id: number | null; message_id: number } };
  } } | null)?.via;

  // Кнопки помощника — тихо: сделанное строками с ссылкой «Отменить», оценка — серыми значками у времени.
  // Остальные (черновики и т. п.) — как обычные кнопки под сообщением.
  const kotButtons = !!m.sender?.assistant && !deleted;
  const allButtons = (m.buttons || []).flat();
  const undos = kotButtons ? allButtons.filter((b) => b.data?.startsWith("undo:")) : [];
  const rates = kotButtons ? allButtons.filter((b) => /^(ok|bad):/.test(b.data || "")) : [];
  const quiet = new Set([...undos, ...rates]);
  const rows = (m.buttons || []).map((r) => r.filter((b) => !quiet.has(b))).filter((r) => r.length);

  async function react(emoji: string) {
    try {
      useStore.getState().upsertMessage(await api.post<Message>(`/api/messages/${m.id}/react`, { emoji }));
    } catch (e) {
      toast((e as Error).message);
    }
  }
  async function pressButton(data: string) {
    try {
      await api.post(`/api/messages/${m.id}/button`, { data });
    } catch (e) {
      toast((e as Error).message);
    }
  }

  return (<>
    <div className={`msg-row ${out ? "out" : ""} ${tail ? "tail" : ""} ${first ? "first" : ""}`} data-mid={m.id}>
      {!out && group && (
        <div className={`avatar-slot ${tail && m.sender && !m.sender.assistant ? "to-dm" : ""}`}
             title={tail && m.sender && !m.sender.assistant ? `Написать лично: ${m.sender.name}` : undefined}
             onClick={() => tail && m.sender && !m.sender.assistant && openDm(m.sender.id)}>
          {tail && m.sender && <Avatar id={m.sender.id} name={m.sender.name} size={34}
            emoji={m.sender.assistant ? useStore.getState().company?.assistants?.[String(m.sender.assistant_level || 1)]?.emoji : undefined}
            locked={(m.sender.assistant_level || 0) > 1} classic={!!m.sender.assistant} />}
        </div>
      )}
      <div className={`bubble ${mediaOnly ? "media-only" : ""} ${jumbo && jumbo <= 3 ? "jumbo" : ""} ${highlight ? "highlight" : ""} ${(via || m.sender?.assistant) && !deleted ? "kot-look" : ""}`} {...press}>
        {showSender && !out && m.sender?.assistant && !mediaOnly && (
          <div className="via"><KotLabel level={m.sender.assistant_level} name={m.sender.name} /></div>
        )}
        {showSender && !out && m.sender && !m.sender.assistant && !mediaOnly && (
          <div className={`sender ${m.sender.assistant ? "" : "to-dm"}`}
               title={m.sender.assistant ? undefined : `Написать лично: ${m.sender.name}`}
               onClick={(e) => { if (m.sender && !m.sender.assistant) { e.stopPropagation(); openDm(m.sender.id); } }}
               style={{ color: m.sender.department && !m.sender.assistant ? tagColor(m.sender.department) : colorFor(m.sender.id) }}>
            {m.sender.name}
            {!m.sender.assistant && <UserTags department={m.sender.department} tags={m.sender.tags} small />}
          </div>
        )}
        {via && !deleted && (
          <div className="via" title={`Отправлено через ${via.name} по просьбе отправителя`}>
            <KotLabel level={via.level} name={via.name} />
          </div>
        )}
        {via?.basis && !deleted && (() => {
          // повод: на каком факте Кот написал — серой строкой; сообщение в группе — ссылкой (если получатель его видит)
          const b = via.basis, l = b.link;
          const open = l ? () => nav(`/chat/${l.chat_id}?${l.topic_id ? `topic=${l.topic_id}&` : ""}msg=${l.message_id}`) : undefined;
          return (
            <div className={`via-basis ${open ? "link" : ""}`} onClick={(e) => { if (open) { e.stopPropagation(); open(); } }}
                 title={open ? "Открыть сообщение" : undefined}>
              {b.quote && <>«{b.quote}» — </>}{b.source}
            </div>
          );
        })()}
        {m.forward && !deleted && <div className="fwd">Переслано от {m.forward.from}{m.forward.chat ? ` · ${m.forward.chat}` : ""}</div>}
        {m.reply_to && !deleted && (
          <div className="quote" onClick={() => onQuote(m.reply_to!.id)}>
            <b>{m.reply_to.sender}</b>
            <span><Emojify text={plain(m.reply_to.text) || "Сообщение"} /></span>
          </div>
        )}
        {deleted ? (
          <span className="text muted"><i>Сообщение удалено</i></span>
        ) : (
          <>
            {media.length > 0 && <Photos items={media} onOpen={(a) => onOpenMedia(a, media)} />}
            {m.kind === "sticker" && <span className="text muted"><i>Стикер</i></span>}
            {voices.map((a) => <Voice key={a.id} a={a} seed={a.id} />)}
            {files.map((a) => <FileCard key={a.id} a={a} />)}
            {m.kind === "poll" && m.poll && <PollView m={m} />}
            {m.kind !== "poll" && m.text && <span className={`text ${jumbo && jumbo <= 3 ? `jumbo${jumbo}` : ""}`}>{jumbo ? <Emojify text={m.text} /> : <Markdown text={m.text} />}</span>}
          </>
        )}
        {undos.length > 0 && (
          <div className="done-list">
            {undos.map((b) => (
              <div className="done-line" key={b.data}>
                {b.line && <span><Markdown text={b.line} /></span>}
                <button className="link-btn" onClick={() => b.data && pressButton(b.data)}>
                  {b.line ? b.text : b.text.replace(/^↩️\s*/, "")}
                </button>
              </div>
            ))}
          </div>
        )}
        {mediaOnly ? <Stamp m={m} out={out} read={read} overlay /> : <Stamp m={m} out={out} read={read} />}
        {rates.length > 0 && (
          <span className="rate">
            {rates.map((b) => (
              <button key={b.data} className="rate-btn" title={b.data?.startsWith("ok:") ? "Полезно" : "Не полезно"}
                      onClick={() => b.data && pressButton(b.data)}>
                {b.data?.startsWith("ok:") ? <ThumbUp /> : <ThumbDown />}
              </button>
            ))}
          </span>
        )}
        {m.reactions.length > 0 && (
          <div className="reactions" style={{ clear: "both" }}>
            {m.reactions.map((r) => (
              <button key={r.emoji} className={`reaction ${me && r.user_ids.includes(me.id) ? "mine" : ""}`} onClick={() => react(r.emoji)}>
                <Emoji e={r.emoji} size={18} /> {r.count}
              </button>
            ))}
          </div>
        )}
        {rows.length > 0 && !deleted && (
          <div className="inline-buttons" style={{ clear: "both" }}>
            {rows.map((row, i) => (
              <div className="ib-row" key={i}>
                {row.map((b, j) => b.url
                  ? <a key={j} href={b.url} target="_blank" rel="noreferrer noopener">{b.text}</a>
                  : <button key={j} onClick={() => b.data && pressButton(b.data)}>{b.text}</button>)}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
    <Hint m={m} group={group} out={out} />
    <OfferCard m={m} group={group} out={out} />
  </>);
}

export default memo(MessageItem);
