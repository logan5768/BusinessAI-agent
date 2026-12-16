import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { create } from "zustand";

import { Emoji } from "../emoji";
import { PALETTE } from "./Tags";
import { colorFor, initials } from "../util";

const LockGlyph = () => (
  <svg viewBox="0 0 24 24" fill="currentColor"><path d="M7 10V7a5 5 0 0110 0v3h1a2 2 0 012 2v8a2 2 0 01-2 2H6a2 2 0 01-2-2v-8a2 2 0 012-2h1zm2 0h6V7a3 3 0 00-6 0v3z" /></svg>
);

/** Замочек второго уровня доступа на аватарке. */
export const LockBadge = ({ size }: { size: number }) => (
  <i className="lock-badge" style={{ width: Math.max(16, size * 0.36), height: Math.max(16, size * 0.36) }}><LockGlyph /></i>
);

export function Avatar({ id, name, size = 48, online, emoji, locked, classic }: {
  id: number | string; name: string; size?: number; online?: boolean; emoji?: string; locked?: boolean;
  classic?: boolean;   // ИИ помощник: эмодзи на объёмной плашке
}) {
  const style = { width: size, height: size, "--c": colorFor(id) } as CSSProperties;
  return (
    <div className={`avatar ${emoji ? "emoji-tile" : "solid"} ${classic ? "classic" : ""}`} style={style}>
      {emoji && classic ? <span style={{ fontSize: size * 0.54 }}>{emoji}</span> : emoji ? <Emoji e={emoji} size={Math.round(size * 0.62)} /> : <span style={{ fontSize: size * 0.38 }}>{initials(name)}</span>}
      {online && <i className="online" />}
      {locked && <LockBadge size={size} />}
    </div>
  );
}


/** Иконка топика: у рабочих топиков отделов — цветная точка, у остальных — эмодзи iPhone
 *  (или первая буква на цветном фоне, если эмодзи нет). */
export function TopicIcon({ topic, size = 40, assistantEmoji, level = 1 }: {
  topic: { id: number; title: string; icon?: string | null; dept?: number | null; loud?: boolean; inbox?: boolean; assistant?: boolean;
           system?: string | null; unread?: number };
  size?: number; assistantEmoji?: string; level?: number;
}) {
  if (topic.assistant) {
    // в топике-помощнике отвечает помощник уровня группы — у топика его аватарка
    return <Avatar id={`a${level}`} name={topic.title} size={size} emoji={assistantEmoji || "🤖"} locked={level > 1} classic />;
  }
  if (topic.system === "alerts") {
    // оповещения: «!» — только пока есть непрочитанные, потом спокойный рупор
    const fresh = (topic.unread || 0) > 0;
    return (
      <div className={`topic-icon ${fresh ? "alert-fresh" : ""}`} style={{ width: size, height: size }}>
        <span className="alert-emoji"><Emoji e={fresh ? "❗" : "📢"} size={Math.round(size * 0.72)} /></span>
      </div>
    );
  }
  if (topic.dept !== null && topic.dept !== undefined) {
    const dot = { width: size * 0.38, height: size * 0.38, "--c": PALETTE[topic.dept % PALETTE.length] } as CSSProperties;
    return (
      <div className="topic-icon" style={{ width: size, height: size }}>
        <i className="dept-dot" style={dot} />
      </div>
    );
  }
  const emoji = topic.icon || (topic.loud ? "📢" : topic.inbox ? "📥" : "");
  if (emoji) {
    return <div className="topic-icon" style={{ width: size, height: size }}><Emoji e={emoji} size={Math.round(size * 0.72)} /></div>;
  }
  const style = { width: size, height: size, "--c": colorFor(topic.id * 7 + 3) } as CSSProperties;
  return (
    <div className="topic-icon tile solid" style={style}>
      <b style={{ fontSize: size * 0.42 }}>{(topic.title.trim()[0] || "#").toUpperCase()}</b>
    </div>
  );
}

export function Modal({ title, children, actions, onClose }: {
  title?: string; children: ReactNode; actions?: ReactNode; onClose: () => void;
}) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);
  // поверх всего экрана: колонка топиков — отдельный слой, внутри неё окно оказалось бы под чатом
  return createPortal(
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog">
        {title && <h3>{title}</h3>}
        <div className="content">{children}</div>
        {actions && <div className="actions">{actions}</div>}
      </div>
    </div>,
    document.body,
  );
}

/** Контекстное меню у точки (x, y), не вылезает за край экрана. */
export function Menu({ x, y, onClose, children }: { x: number; y: number; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ left: x, top: y });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const fit = () => {
      const r = el.getBoundingClientRect();
      setPos({
        left: Math.max(8, Math.min(x, window.innerWidth - r.width - 8)),
        top: Math.max(8, Math.min(y, window.innerHeight - r.height - 8)),
      });
    };
    fit();
    const ro = new ResizeObserver(fit);   // содержимое меню выросло (например, форма) — не уходить за край экрана
    ro.observe(el);
    return () => ro.disconnect();
  }, [x, y]);
  return createPortal(
    <>
      <div className="overlay clear" onMouseDown={onClose} onTouchStart={onClose} />
      <div className="menu" ref={ref} style={pos}>{children}</div>
    </>,
    document.body,
  );
}

export function MenuItem({ icon, children, onClick, danger }: {
  icon?: ReactNode; children: ReactNode; onClick: () => void; danger?: boolean;
}) {
  return (
    <button className={`item ${danger ? "danger" : ""}`} onClick={onClick}>
      {icon}
      <span>{children}</span>
    </button>
  );
}

export function Toggle({ on, onChange }: { on: boolean; onChange: (v: boolean) => void }) {
  return <button className={`toggle ${on ? "on" : ""}`} onClick={() => onChange(!on)} aria-pressed={on} />;
}

const useToast = create<{ text: string | null; show(t: string): void }>((set) => {
  let timer: number | undefined;
  return {
    text: null,
    show(text) {
      window.clearTimeout(timer);
      set({ text });
      timer = window.setTimeout(() => set({ text: null }), 2600);
    },
  };
});

export const toast = (text: string) => useToast.getState().show(text);

/** Подтверждение внутри портала (системный confirm() в приложениях и встроенных браузерах часто молча отвечает «нет»). */
type Ask = { text: string; ok: string; resolve: (v: boolean) => void };
const useAsk = create<{ q: Ask | null }>(() => ({ q: null }));
export function ask(text: string, ok = "Удалить"): Promise<boolean> {
  return new Promise((resolve) => {
    useAsk.getState().q?.resolve(false);
    useAsk.setState({ q: { text, ok, resolve } });
  });
}
export function Asks() {
  const q = useAsk((s) => s.q);
  if (!q) return null;
  const done = (v: boolean) => { useAsk.setState({ q: null }); q.resolve(v); };
  return (
    <Modal onClose={() => done(false)} actions={<>
      <button className="btn flat" onClick={() => done(false)}>Отмена</button>
      <button className="btn danger" autoFocus onClick={() => done(true)}>{q.ok}</button>
    </>}>
      <p className="ask-text">{q.text}</p>
    </Modal>
  );
}

export function Toasts() {
  const text = useToast((s) => s.text);
  return text ? <div className="toast">{text}</div> : null;
}

/** Широкий экран (десктоп): группа открывается как в Telegram — полоса чатов, топики и топик рядом. */
const WIDE = "(min-width: 800px)";
export function useWide(): boolean {
  const [wide, setWide] = useState(() => window.matchMedia(WIDE).matches);
  useEffect(() => {
    const mq = window.matchMedia(WIDE);
    const on = () => setWide(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return wide;
}

export function Spinner() {
  return <div className="spinner" />;
}

/** Длинное нажатие (телефон) и правый клик (компьютер) открывают меню. */
export function useLongPress(onOpen: (x: number, y: number) => void) {
  const timer = useRef<number | undefined>(undefined);
  const start = useRef<{ x: number; y: number } | null>(null);
  return {
    onContextMenu: (e: React.MouseEvent) => {
      e.preventDefault();
      onOpen(e.clientX, e.clientY);
    },
    onTouchStart: (e: React.TouchEvent) => {
      const t = e.touches[0];
      start.current = { x: t.clientX, y: t.clientY };
      timer.current = window.setTimeout(() => {
        if (start.current) {
          navigator.vibrate?.(20);
          onOpen(start.current.x, start.current.y);
        }
      }, 450);
    },
    onTouchMove: (e: React.TouchEvent) => {
      const t = e.touches[0];
      if (start.current && Math.hypot(t.clientX - start.current.x, t.clientY - start.current.y) > 10) {
        window.clearTimeout(timer.current);
        start.current = null;
      }
    },
    onTouchEnd: () => {
      window.clearTimeout(timer.current);
      start.current = null;
    },
  };
}
