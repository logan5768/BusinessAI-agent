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
  const [who, setWho] = useState<string[]>(ev?.tags || (admin ? [] : own.slice(0, 1)));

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

export default function Calendar({ chat }: { chat: ChatDetail }) {
  const nav = useNavigate();
  const tagColor = useTagColor();
  const today = new Date();
  const ACCENT = "#3390ec";
  // цвет события: тег (свой — в первую очередь), «для всех» — синий
  const colorOf = (e: CalEvent) => {
    if (!e.tags.length) return ACCENT;
    const me = useStore.getState().me;
    const own = e.tags.find((t) => t === me?.department || me?.tags.includes(t));
    return tagColor(own || e.tags[0]);
  };
  const fill = (evs: CalEvent[]): { style?: React.CSSProperties; solid: boolean } => {
    if (!evs.length) return { solid: false };
    const seen = new Map<string, boolean>();
    for (const e of [...evs].sort((x, y) => Number(y.mine) - Number(x.mine))) {
      const c = colorOf(e);
      seen.set(c, (seen.get(c) || false) || e.mine);
    }
    // свой тег — сплошной цвет; для всех и чужие теги — прозрачный оттенок с цветной рамкой
    const parts = [...seen].map(([c, mine]) => (mine ? c : `color-mix(in srgb, ${c} 18%, transparent)`));
    const step = 100 / parts.length;
    const background = parts.length === 1 ? parts[0]
      : `linear-gradient(135deg, ${parts.map((p, i) => `${p} ${i * step}% ${(i + 1) * step}%`).join(", ")})`;
    const solid = [...seen.values()].some(Boolean);
    const ring = solid ? undefined : `inset 0 0 0 1.5px color-mix(in srgb, ${[...seen.keys()][0]} 55%, transparent)`;
    return { style: { background, boxShadow: ring }, solid };
  };
  const [month, setMonth] = useState(new Date(today.getFullYear(), today.getMonth(), 1));
  const [day, setDay] = useState(today);
  const [events, setEvents] = useState<CalEvent[]>([]);
  const [edit, setEdit] = useState<CalEvent | "new" | null>(null);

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

  const byDay = useMemo(() => {
    const m: Record<string, CalEvent[]> = {};
    for (const e of events) (m[dayKey(new Date(e.starts_at))] ||= []).push(e);
    return m;
  }, [events]);
  const first = (month.getDay() + 6) % 7;
  const cells = Array.from({ length: 42 }, (_, i) => new Date(month.getFullYear(), month.getMonth(), i - first + 1));
  const list = byDay[dayKey(day)] || [];
  const shift = (n: number) => setMonth(new Date(month.getFullYear(), month.getMonth() + n, 1));
  const done = () => { setEdit(null); load(); useStore.getState().loadChat(chat.id).catch(() => {}); };

  return (
    <>
      <div className="header">
        <button className="icon-btn" onClick={() => nav(`/chat/${chat.id}`)}><Back /></button>
        <div className="title"><b>Календарь</b><small><Emojify text={chat.title} /></small></div>
        <button className="icon-btn" title="Новое событие" onClick={() => setEdit("new")}><Plus /></button>
      </div>
      <div className="page">
        <div className="page-inner">
          <div className="card-box cal">
            <div className="cal-head">
              <button className="icon-btn" onClick={() => shift(-1)}>‹</button>
              <b>{MONTHS[month.getMonth()]} {month.getFullYear()}</b>
              <button className="icon-btn" onClick={() => shift(1)}>›</button>
            </div>
            <div className="cal-grid">
              {WEEK.map((w) => <span key={w} className="wd">{w}</span>)}
              {cells.map((d) => {
                const f = fill(byDay[dayKey(d)] || []);
                const cls = [d.getMonth() !== month.getMonth() && "other", dayKey(d) === dayKey(today) && "today",
                  dayKey(d) === dayKey(day) && "sel", f.style && "busy", f.solid && "solid"].filter(Boolean).join(" ");
                return (
                  <button key={dayKey(d)} className={cls} style={f.style} onClick={() => setDay(d)}>{d.getDate()}</button>
                );
              })}
            </div>
          </div>
          <div className="section">{day.toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long" })}</div>
          <div className="card-box">
            {list.length === 0 && <div className="ev-empty">Событий нет</div>}
            {list.map((e) => (
              <div key={e.id} className={`ev-row ${e.mine ? "" : "other"}`} style={{ "--c": colorOf(e) } as React.CSSProperties}
                   onClick={() => e.can_edit && setEdit(e)}>
                <div className="ev-time">{eventWhen(e, false)}</div>
                <div className="ev-body">
                  <b><Emojify text={e.title} /></b>
                  {(e.place || e.notes) && <small>{[e.place, e.notes].filter(Boolean).join(" · ")}</small>}
                  <span className="ev-tags">{e.tags.length ? e.tags.map((t) => <i key={t} style={{ "--c": tagColor(t) } as React.CSSProperties}>{t}</i>)
                    : <i style={{ "--c": ACCENT } as React.CSSProperties}>Для всех</i>}</span>
                </div>
              </div>
            ))}
          </div>
          <p className="hint center">Сплошной цвет — события вашего тега, прозрачный — для всех и других отделов. Отмечайте события своим тегом. Кот ИИ тоже знает календарь.</p>
        </div>
      </div>
      {edit && <EventEditor chat={chat} ev={edit === "new" ? null : edit} day={day} onClose={() => setEdit(null)} onDone={done} />}
    </>
  );
}
