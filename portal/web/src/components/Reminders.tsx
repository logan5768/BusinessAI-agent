import { useEffect, useRef, useState } from "react";

import { api } from "../api";
import { useStore } from "../store";
import type { Reminder } from "../types";
import { useWide } from "./ui";

const HIDE_AFTER = 6000;   // после первого действия сотрудника в портале карточка уезжает через 6 секунд

/** Напоминания поверх портала: на компьютере — снизу справа, на телефоне — сверху.
 *  Не мешают работать; пока сотрудник ничего не делает, будильник покачивается и ждёт. */
export default function Reminders() {
  const me = useStore((s) => s.me);
  const items = useStore((s) => s.reminders);
  const wide = useWide();

  useEffect(() => {   // пришли, пока портал был закрыт, — показать при открытии
    if (!me) return;
    api.get<Reminder[]>("/api/reminders/fresh").then((list) => {
      if (list.length) useStore.setState((s) => ({ reminders: [...s.reminders.filter((x) => !list.some((y) => y.id === x.id)), ...list] }));
    }).catch(() => {});
  }, [me]);

  if (!items.length) return null;
  const shown = items.slice(-2);   // не больше двух карточек — остальные счётчиком
  const more = items.length - shown.length;
  return (
    <div className={`reminders ${wide ? "wide" : "narrow"}`} role="status" aria-live="polite">
      {more > 0 && <div className="reminder-more">ещё {more} {more === 1 ? "напоминание" : more < 5 ? "напоминания" : "напоминаний"} — в чате с помощником</div>}
      {shown.map((r) => <Card key={r.id} r={r} />)}
    </div>
  );
}

function drop(id: number) {
  useStore.setState((s) => ({ reminders: s.reminders.filter((x) => x.id !== id) }));
}

function Card({ r }: { r: Reminder }) {
  const [leaving, setLeaving] = useState(false);
  const [counting, setCounting] = useState(false);
  const timer = useRef<number | undefined>(undefined);

  function close(seen = true) {
    setLeaving(true);
    window.clearTimeout(timer.current);
    if (seen) api.post(`/api/reminders/${r.id}/seen`).catch(() => {});
    window.setTimeout(() => drop(r.id), 250);
  }

  useEffect(() => {
    // любое действие в портале запускает отсчёт; без действий карточка ждёт сколько угодно
    const start = () => {
      if (timer.current !== undefined) return;
      setCounting(true);
      timer.current = window.setTimeout(() => close(), HIDE_AFTER);
    };
    const opts = { capture: true, passive: true } as const;
    const arm = window.setTimeout(() => {   // само появление карточки не считается действием
      for (const e of ["pointerdown", "keydown", "wheel", "touchstart"]) window.addEventListener(e, start, opts);
    }, 400);
    return () => {
      window.clearTimeout(arm);
      for (const e of ["pointerdown", "keydown", "wheel", "touchstart"]) window.removeEventListener(e, start, opts);
      window.clearTimeout(timer.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function snooze() {
    close(false);
    try {
      await api.post(`/api/reminders/${r.id}/snooze`, { minutes: 10 });
    } catch { /* напоминание уже удалено */ }
  }

  const when = new Date(r.due_at || Date.now()).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  return (
    <div className={`reminder-card ${leaving ? "leaving" : ""} ${counting ? "counting" : "waiting"}`}>
      <span className="reminder-alarm" aria-hidden="true">⏰</span>
      <div className="reminder-body">
        <div className="reminder-head">Напоминание{r.author ? ` от ${r.author}` : ""} · {when}</div>
        <div className="reminder-text">{r.text}</div>
        <div className="reminder-actions">
          <button onClick={snooze}>+10 мин</button>
          <button onClick={() => close()}>Готово</button>
        </div>
      </div>
      {counting && <i className="reminder-timer" style={{ animationDuration: `${HIDE_AFTER}ms` }} />}
    </div>
  );
}
