import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api, qs } from "../api";
import { Emojify } from "../emoji";
import { useStore } from "../store";
import type { CalEvent, ChatDetail } from "../types";
import { TagPicker } from "./editors";
import { useTagColor } from "./Tags";
import { Back, Plus } from "./Icons";
import { Modal, toast } from "./ui";

// Календарь группы: месяц с отметками событий и список событий выбранного дня.
// Событие для всех или для сотрудников с нужными тегами (отдел, особый тег).

const MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];
const WEEK = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const dayKey = (d: Date) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
const pad = (n: number) => String(n).padStart(2, "0");
const hhmm = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;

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
  const admin = me.role !== "member";
  const own = [me.department, ...me.tags].filter(Boolean) as string[];
  const tags = admin ? [...(company?.departments || []), ...(company?.special_tags || [])] : own;
  const start = ev ? new Date(ev.starts_at) : new Date(day.getFullYear(), day.getMonth(), day.getDate(), 10, 0);
  const [title, setTitle] = useState(ev?.title || "");
  const [date, setDate] = useState(`${start.getFullYear()}-${pad(start.getMonth() + 1)}-${pad(start.getDate())}`);
  const [from, setFrom] = useState(hhmm(start));
  const [to, setTo] = useState(ev?.ends_at ? hhmm(new Date(ev.ends_at)) : "");
  const [allDay, setAllDay] = useState(ev?.all_day || false);
  const [place, setPlace] = useState(ev?.place || "");
  const [notes, setNotes] = useState(ev?.notes || "");
  const [who, setWho] = useState<string[]>(ev?.tags || own.slice(0, 1));

  async function save() {
    const at = (t: string) => new Date(`${date}T${allDay ? "00:00" : t}`).toISOString();
    const body = { title, starts_at: at(from), ends_at: !allDay && to ? at(to) : null, all_day: allDay, place, notes, tags: who };
    try {
      if (ev) await api.patch(`/api/events/${ev.id}`, body);
      else await api.post(`/api/chats/${chat.id}/events`, body);
      onDone();
    } catch (e) {
      toast((e as Error).message);
    }
  }
  async function remove() {
    if (!ev || !window.confirm(`Удалить событие «${ev.title}»?`)) return;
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
        {!allDay && <input className="input" type="time" value={from} onChange={(e) => setFrom(e.target.value)} />}
        {!allDay && <input className="input" type="time" value={to} onChange={(e) => setTo(e.target.value)} title="Окончание (необязательно)" />}
      </div>
      <label style={{ display: "flex", gap: 8, marginTop: 8 }}><input type="checkbox" checked={allDay} onChange={(e) => setAllDay(e.target.checked)} /> Весь день</label>
      <label className="field-label">Место</label>
      <input className="input" value={place} maxLength={200} onChange={(e) => setPlace(e.target.value)} />
      <label className="field-label">Описание</label>
      <textarea className="input" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} />
      <TagPicker label={admin ? "Тег события (пусто — для всех)" : "Тег события — ваш отдел или ваш тег"} value={who} options={tags} onChange={setWho} />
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

export default function Calendar({ chat }: { chat: ChatDetail }) {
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
        {(e.place || e.notes) && <small>{[e.place, e.notes].filter(Boolean).join(" · ")}</small>}
        <span className="ev-tags">{e.tags.length ? e.tags.map((t) => <i key={t} style={cv(tagColor(t))}>{t}</i>)
          : <i style={cv(ACCENT)}>Для всех</i>}</span>
      </div>
    </div>
  );

  return (
    <>
      <div className="header">
        <button className="icon-btn" onClick={() => nav(`/chat/${chat.id}`)}><Back /></button>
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
              <span>Добавить событие{ownTags[0] ? <> отдела <b>{ownTags[0]}</b></> : ""}</span>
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
