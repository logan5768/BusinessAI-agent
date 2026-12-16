import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";

import { api, qs } from "../api";
import { Emojify } from "../emoji";
import { useStore } from "../store";
import type { CalEvent, ChatDetail } from "../types";
import { TagPicker } from "./editors";
import { useTagColor } from "./Tags";
import { Back, Plus } from "./Icons";
import { Modal, ask, toast } from "./ui";

// Календарь группы: месяц с отметками событий и список событий выбранного дня.
// Событие для всех или для сотрудников с нужными тегами (отдел, особый тег).

const MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];
const WEEK = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const dayKey = (d: Date) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
const pad = (n: number) => String(n).padStart(2, "0");
const hhmm = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;

// Время как в профессиональных календарях: одно поле «10:00», можно напечатать («930», «9.30», «9»),
// по клику — список с шагом 15 минут, прокрученный к выбранному. Для окончания список начинается после
// начала и показывает длительность: «11:00 (1 ч)».
const toMin = (t: string) => { const [h, m] = t.split(":").map(Number); return h * 60 + m; };
const fromMin = (n: number) => `${pad(Math.floor(n / 60) % 24)}:${pad(n % 60)}`;

function parseTime(raw: string): string | null {
  const d = raw.replace(/[^\d]/g, "");
  if (!d) return null;
  const [h, m] = d.length <= 2 ? [+d, 0] : [+d.slice(0, d.length - 2), +d.slice(-2)];
  return h < 24 && m < 60 ? `${pad(h)}:${pad(m)}` : null;
}

function duration(min: number): string {
  const h = Math.floor(min / 60), m = min % 60;
  return [h && `${h} ч`, m && `${m} мин`].filter(Boolean).join(" ");
}

function TimeField({ value, onChange, after, placeholder }: {
  value: string; onChange: (v: string) => void; after?: string; placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top?: number; bottom?: number }>({ left: 0 });
  const [text, setText] = useState(value);
  const box = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => setText(value), [value]);
  const slots = useMemo(() => {
    const start = after ? toMin(after) + 15 : 0;
    const out: { t: string; note?: string }[] = [];
    for (let n = start; n < 24 * 60; n += 15) {   // окончание — в тот же день
      out.push({ t: fromMin(n), note: after ? duration(n - toMin(after)) : undefined });
    }
    return out;
  }, [after]);
  useEffect(() => {
    if (!open) return;
    const near = list.current?.querySelector(".sel") || list.current?.querySelector(`[data-t="${value ? fromMin(Math.round(toMin(value) / 15) * 15) : "09:00"}"]`);
    near?.scrollIntoView({ block: "center" });
    const outside = (e: Event) => !box.current?.contains(e.target as Node) && !list.current?.contains(e.target as Node);
    const close = (e: Event) => { if (outside(e)) setOpen(false); };
    document.addEventListener("pointerdown", close);
    document.addEventListener("scroll", close, true);   // окно прокрутили — список закрываем, а не бросаем висеть
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
  }, [open]);   // eslint-disable-line react-hooks/exhaustive-deps
  function commit() {
    if (!text.trim()) { if (placeholder) onChange(""); else setText(value); return; }
    const t = parseTime(text);
    if (t && (!after || toMin(t) > toMin(after))) onChange(t);
    else setText(value);
  }
  function pick(t: string) { onChange(t); setText(t); setOpen(false); }
  return (
    <div className="time-field" ref={box}>
      <input className="input" value={text} placeholder={placeholder} inputMode="numeric" maxLength={5}
             onFocus={(e) => {
               // список — поверх всего (окно события прокручивается и обрезало бы его); вниз, а если не влезает — вверх
               const r = e.target.getBoundingClientRect();
               setPos(window.innerHeight - r.bottom > 250 ? { left: r.left, top: r.bottom + 4 }
                                                          : { left: r.left, bottom: window.innerHeight - r.top + 4 });
               setOpen(true); e.target.select();
             }} onChange={(e) => setText(e.target.value)}
             onBlur={commit}
             onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); commit(); setOpen(false); } if (e.key === "Escape") setOpen(false); }} />
      {open && createPortal(
        <div className="time-list" ref={list} style={pos}>
          {placeholder && <button type="button" className={!value ? "sel" : ""} onMouseDown={(e) => e.preventDefault()} onClick={() => pick("")}>без окончания</button>}
          {slots.map((s) => (
            <button type="button" key={s.t} data-t={s.t} className={s.t === value ? "sel" : ""}
                    onMouseDown={(e) => e.preventDefault()} onClick={() => pick(s.t)}>
              {s.t}{s.note && <small> ({s.note})</small>}
            </button>
          ))}
        </div>, document.body,
      )}
    </div>
  );
}

export function eventWhen(e: CalEvent, withDay = true): string {
  const s = new Date(e.starts_at);
  const today = new Date();
  const tomorrow = new Date(today.getTime() + 86400000);
  const day = dayKey(s) === dayKey(today) ? "Сегодня" : dayKey(s) === dayKey(tomorrow) ? "Завтра"
    : s.toLocaleDateString("ru-RU", { day: "numeric", month: "long", weekday: "short" });
  const time = e.all_day ? "весь день" : hhmm(s) + (e.ends_at ? `–${hhmm(new Date(e.ends_at))}` : "");
  return withDay ? `${day}, ${time}` : time;
}

function EventEditor({ chat, ev, day, onClose, onDone }: {
  chat: ChatDetail; ev: CalEvent | null; day: Date; onClose: () => void; onDone: () => void;
}) {
  const company = useStore((s) => s.company);
  const me = useStore((s) => s.me)!;
  const admin = me.admin;
  const own = [me.department, ...me.tags].filter(Boolean) as string[];
  const tags = admin ? (company?.departments || []) : own;
  const start = ev ? new Date(ev.starts_at) : new Date(day.getFullYear(), day.getMonth(), day.getDate(), 10, 0);
  const [title, setTitle] = useState(ev?.title || "");
  const [date, setDate] = useState(`${start.getFullYear()}-${pad(start.getMonth() + 1)}-${pad(start.getDate())}`);
  const [from, setFrom] = useState(hhmm(start));
  const [to, setTo] = useState(ev?.ends_at ? hhmm(new Date(ev.ends_at)) : "");
  const [allDay, setAllDay] = useState(ev?.all_day || false);
  const [notes, setNotes] = useState(ev?.notes || "");
  const [who, setWho] = useState<string[]>(ev?.tags || own.slice(0, 1));
  // сдвиг начала двигает и окончание — длительность сохраняется (как в календарях)
  function moveStart(t: string) {
    if (to) {
      const end = toMin(t) + (toMin(to) - toMin(from));
      setTo(end < 24 * 60 ? fromMin(end) : "");
    }
    setFrom(t);
  }

  async function save() {
    const at = (t: string) => new Date(`${date}T${allDay ? "00:00" : t}`).toISOString();
    const body = { title, starts_at: at(from), ends_at: !allDay && to ? at(to) : null, all_day: allDay, notes, tags: who };
    try {
      if (ev) await api.patch(`/api/events/${ev.id}`, body);
      else await api.post(`/api/chats/${chat.id}/events`, body);
      onDone();
    } catch (e) {
      toast((e as Error).message);
    }
  }
  async function remove() {
    if (!ev || !await ask(`Удалить событие «${ev.title}»?`)) return;
    try {
      await api.del(`/api/events/${ev.id}`);
      onDone();
    } catch (e) {
      toast((e as Error).message);
    }
  }
  return (
    <Modal title={ev ? "Событие" : "Новое событие"} onClose={onClose} actions={<>
      {ev && <button className="btn flat" style={{ color: "var(--danger)", marginRight: "auto" }} onClick={remove}>Удалить</button>}
      <button className="btn flat" onClick={onClose}>Отмена</button>
      <button className="btn" disabled={!title.trim() || !date || (!admin && !who.length)} onClick={save}>Сохранить</button>
    </>}>
      <label className="field-label">Название</label>
      <input className="input" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} autoFocus placeholder="Собрание, сдача отчёта…" />
      <label className="field-label">Когда</label>
      <div className="ev-when">
        <input className="input" type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        {!allDay && <TimeField value={from} onChange={moveStart} />}
        {!allDay && <span className="time-dash">–</span>}
        {!allDay && <TimeField value={to} onChange={setTo} after={from} placeholder="до" />}
      </div>
      <label style={{ display: "flex", gap: 8, marginTop: 8 }}><input type="checkbox" checked={allDay} onChange={(e) => setAllDay(e.target.checked)} /> Весь день</label>
      <label className="field-label">Описание</label>
      <textarea className="input" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} />
      <TagPicker label={admin ? "Для кого" : "Для кого — ваш отдел"} empty={admin ? "для всех" : "выберите"} value={who} options={tags} onChange={setWho} />
      {!admin && !own.length && <p className="hint">Выберите себе отдел в настройках — тогда сможете отмечать события.</p>}
    </Modal>
  );
}

const ACCENT = "#3390ec";

/** Светлый цвет (жёлтый) — на нём тёмный текст, на остальных — белый. */
function onColor(hex: string) {
  const n = parseInt(hex.slice(1), 16);
  const lum = 0.299 * ((n >> 16) & 255) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255);
  return lum > 170 ? "#3d3300" : "#fff";
}

const MINE_KEY = "calendar:only-mine";

export default function Calendar({ chat, forum }: { chat: ChatDetail; forum?: boolean }) {
  const nav = useNavigate();
  const tagColor = useTagColor();
  const me = useStore((s) => s.me)!;
  const today = new Date();
  const [month, setMonth] = useState(new Date(today.getFullYear(), today.getMonth(), 1));
  const [day, setDay] = useState(today);
  const [events, setEvents] = useState<CalEvent[]>([]);
  const [edit, setEdit] = useState<CalEvent | "new" | null>(null);
  const [onlyMine, setOnlyMine] = useState(() => {
    try { return localStorage.getItem(MINE_KEY) === "1"; } catch { return false; }
  });
  const chooseMine = (v: boolean) => {
    setOnlyMine(v);
    try { localStorage.setItem(MINE_KEY, v ? "1" : "0"); } catch { /* ignore */ }
  };

  const ownTags = [me.department, ...me.tags].filter(Boolean) as string[];
  // ваше событие: вашего отдела или тега, или для всех; остальное — других отделов
  const active = (e: CalEvent) => e.mine || !e.tags.length;
  const colorOf = (e: CalEvent) => {
    if (!e.tags.length) return ACCENT;
    return tagColor(e.tags.find((t) => ownTags.includes(t)) || e.tags[0]);
  };

  const load = useCallback(() => {
    const start = new Date(month.getFullYear(), month.getMonth(), 1 - 7);
    const end = new Date(month.getFullYear(), month.getMonth() + 1, 7);
    api.get<CalEvent[]>(`/api/chats/${chat.id}/events${qs({ start: start.toISOString(), end: end.toISOString() })}`)
      .then(setEvents).catch((e) => toast(e.message));
  }, [chat.id, month]);
  useEffect(load, [load]);
  useEffect(() => {
    const on = (e: Event) => (e as CustomEvent).detail?.chat_id === chat.id && load();
    window.addEventListener("portal:events", on);
    return () => window.removeEventListener("portal:events", on);
  }, [chat.id, load]);

  const shown = onlyMine ? events.filter(active) : events;
  const byDay = useMemo(() => {
    const m: Record<string, CalEvent[]> = {};
    for (const e of shown) (m[dayKey(new Date(e.starts_at))] ||= []).push(e);
    for (const k in m) m[k].sort((a, b) => Number(active(b)) - Number(active(a)) || a.starts_at.localeCompare(b.starts_at));
    return m;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown]);
  const otherTags = [...new Set(events.filter((e) => !active(e)).flatMap((e) => e.tags))];
  const first = (month.getDay() + 6) % 7;
  const cells = Array.from({ length: 42 }, (_, i) => new Date(month.getFullYear(), month.getMonth(), i - first + 1));
  const list = byDay[dayKey(day)] || [];
  const mineList = list.filter(active);
  const otherList = list.filter((e) => !active(e));
  const shift = (n: number) => setMonth(new Date(month.getFullYear(), month.getMonth() + n, 1));
  const done = () => { setEdit(null); load(); useStore.getState().loadChat(chat.id).catch(() => {}); };
  const cv = (c: string) => ({ "--c": c } as React.CSSProperties);

  const row = (e: CalEvent) => (
    <div key={e.id} className={`ev-row ${active(e) ? "" : "other"}`} style={cv(colorOf(e))} onClick={() => e.can_edit && setEdit(e)}>
      <div className="ev-time">{eventWhen(e, false)}</div>
      <div className="ev-body">
        <b><Emojify text={e.title} /></b>
        {e.notes && <small>{e.notes}</small>}
        <span className="ev-tags">{e.tags.length ? e.tags.map((t) => <i key={t} style={cv(tagColor(t))}>{t}</i>)
          : <i style={cv(ACCENT)}>Для всех</i>}</span>
      </div>
    </div>
  );

  return (
    <>
      <div className="header">
        {!forum && <button className="icon-btn" onClick={() => nav(`/chat/${chat.id}`)}><Back /></button>}
        <div className="title"><b>Календарь</b><small><Emojify text={chat.title} /></small></div>
      </div>
      <div className="page">
        <div className="page-inner wide">
          <div className="card-box cal">
            <div className="cal-head">
              <button className="icon-btn" onClick={() => shift(-1)}>‹</button>
              <b>{MONTHS[month.getMonth()]} {month.getFullYear()}</b>
              <button className="icon-btn" onClick={() => shift(1)}>›</button>
            </div>
            <div className="cal-bar">
              <div className="cal-legend">
                {ownTags.map((t) => <span key={t} className="lg"><i className="sw" style={cv(tagColor(t))} />{t}</span>)}
                <span className="lg"><i className="sw" style={cv(ACCENT)} />для всех</span>
                {!onlyMine && (
                  <span className="lg muted-lg"><i className="sw off" />
                    другие отделы{otherTags.length > 0 && <span className="lg-dots">{otherTags.map((t) => <em key={t} title={t} style={cv(tagColor(t))} />)}</span>}
                  </span>
                )}
              </div>
              <div className="cal-switch">
                <button className={!onlyMine ? "on" : ""} onClick={() => chooseMine(false)}>Все отделы</button>
                <button className={onlyMine ? "on" : ""} onClick={() => chooseMine(true)}>Только мои</button>
              </div>
            </div>
            {!ownTags.length && <p className="hint" style={{ padding: "0 14px" }}>Выберите отдел в настройках — дни вашего отдела будут выделены его цветом.</p>}
            <div className="cal-grid">
              {WEEK.map((w) => <span key={w} className="wd">{w}</span>)}
              {cells.map((d) => {
                const evs = byDay[dayKey(d)] || [];
                const mine = evs.filter(active);
                const others = evs.filter((e) => !active(e));
                const base = mine[0] ? colorOf(mine[0]) : null;
                const cls = ["cal-day", base ? "mine" : others.length ? "others" : "",
                  d.getMonth() !== month.getMonth() && "out", dayKey(d) === dayKey(today) && "today",
                  dayKey(d) === dayKey(day) && "sel"].filter(Boolean).join(" ");
                const style = base ? ({ "--c": base, "--on": onColor(base) } as React.CSSProperties) : undefined;
                const dots = [...new Set(others.map(colorOf))].slice(0, 4);
                return (
                  <button key={dayKey(d)} className={cls} style={style} onClick={() => setDay(d)}
                          title={evs.map((e) => e.title).join("\n") || undefined}>
                    <span className="num">{d.getDate()}</span>
                    {evs.length > 0 && (
                      <span className="pills">
                        {evs.slice(0, 2).map((e) => (
                          <i key={e.id} className={active(e) ? "p-mine" : "p-other"} style={cv(colorOf(e))}>
                            {e.title}
                          </i>
                        ))}
                        {evs.length > 2 && <i className="more">ещё {evs.length - 2}</i>}
                      </span>
                    )}
                    {dots.length > 0 && <span className="dots">{dots.map((c) => <em key={c} style={cv(c)} />)}</span>}
                  </button>
                );
              })}
            </div>
          </div>
          <div className="section">{day.toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long" })}</div>
          <div className="card-box">
            <button className="ev-add" onClick={() => setEdit("new")}>
              <span className="ev-add-plus" style={cv(ownTags[0] ? tagColor(ownTags[0]) : ACCENT)}><Plus width={18} /></span>
              <span>Добавить событие</span>
            </button>
            {mineList.map(row)}
          </div>
          {otherList.length > 0 && (
            <>
              <div className="section">Другие отделы</div>
              <div className="card-box">{otherList.map(row)}</div>
            </>
          )}
          <p className="hint center">Цветом выделены дни вашего отдела и события для всех, серые — только других отделов.
            Нажмите на дату, чтобы добавить событие. Кот ИИ тоже знает календарь.</p>
        </div>
      </div>
      {edit && <EventEditor chat={chat} ev={edit === "new" ? null : edit} day={day} onClose={() => setEdit(null)} onDone={done} />}
    </>
  );
}
