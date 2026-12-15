import { useState } from "react";
import { api } from "../api";
import { useStore } from "../store";
import type { Tag } from "../types";
import { Lock, Shield } from "./Icons";
import { Menu, Toggle, toast } from "./ui";

// Цвета тегов = цвета шариков топиков отделов (одна палитра). Тег всегда рядом с сотрудником.
export const PALETTE = ["#e53935", "#fb8c00", "#fdd835", "#43a047", "#00acc1", "#1e88e5", "#8e24aa", "#d81b60",
  "#6d4c41", "#546e7a", "#7cb342", "#3949ab"];

export function useTagColor() {
  const tags = useStore((s) => s.company?.tags);
  return (name: string) => {
    const t = tags?.find((x) => x.name === name);
    return t ? PALETTE[t.color % PALETTE.length] : "#8a939c";
  };
}

/** Цветной тег сотрудника (у сотрудника один тег; старые сложенные — тоже покажем). */
export function UserTags({ department, tags, small }: { department?: string | null; tags?: string[]; small?: boolean }) {
  const color = useTagColor();
  const all = [department, ...(tags || [])].filter(Boolean) as string[];
  if (!all.length) return null;
  return (
    <span className={`user-tags ${small ? "small" : ""}`}>
      {all.map((t) => <i key={t} style={{ "--c": color(t) } as React.CSSProperties}>{t}</i>)}
    </span>
  );
}

/** Один тег сотрудника: выпадающий список, внутри — «+» для нового тега с правами. */
export function TagPicker({ value, onPick }: { value: string | null; onPick: (name: string) => void }) {
  const me = useStore((s) => s.me)!;
  const company = useStore((s) => s.company);
  const color = useTagColor();
  const [at, setAt] = useState<{ x: number; y: number; w: number } | null>(null);
  const [draft, setDraft] = useState<{ name: string; admin: boolean; special: boolean } | null>(null);
  const owner = me.role === "owner";
  const list = company?.tags || [];

  function why(t: Tag): string | null {
    if (t.special && me.level < 2) return "нужен вход по QR второго уровня";
    if (t.admin && me.role === "member") return "выдаёт владелец";
    return null;
  }
  function close() { setAt(null); setDraft(null); }
  async function create() {
    if (!draft) return;
    try {
      const r = await api.post<{ tags: Tag[] }>("/api/admin/tags", { name: draft.name, admin: draft.admin, special: draft.special });
      const c = useStore.getState().company;
      if (c) useStore.setState({ company: { ...c, tags: r.tags, departments: r.tags.map((t) => t.name) } });
      const made = r.tags.find((t) => t.name.toLowerCase() === draft.name.trim().toLowerCase());
      if (made && !why(made)) onPick(made.name);
      close();
    } catch (e) {
      toast((e as Error).message);
    }
  }

  return (
    <>
      <button className="tag-pick" onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        setAt({ x: r.left, y: r.bottom + 6, w: Math.max(r.width, 280) });
      }}>
        {value ? <span className="user-tags"><i style={{ "--c": color(value) } as React.CSSProperties}>{value}</i></span> : <span className="muted">Выберите тег</span>}
        <svg viewBox="0 0 24 24" width="18" height="18"><path d="M7 10l5 5 5-5" fill="none" stroke="currentColor" strokeWidth="2" /></svg>
      </button>
      {at && (
        <Menu x={at.x} y={at.y} onClose={close}>
          <div className="tag-menu" style={{ width: at.w }}>
            {list.map((t) => {
              const no = why(t);
              return (
                <button key={t.name} className={`item ${t.name === value ? "on" : ""}`} disabled={!!no} title={no || ""}
                  onClick={() => { onPick(t.name); close(); }}>
                  <i className="dot" style={{ background: PALETTE[t.color % PALETTE.length] }} />
                  <span className="name">{t.name}{no && <small>{no}</small>}</span>
                  {t.admin && <Shield className="perm" aria-label="редактирование портала" />}
                  {t.special && <Lock className="perm" aria-label="второй уровень доступа" />}
                  {t.name === value && <b className="check">✓</b>}
                </button>
              );
            })}
            {me.admin && !draft && (
              <button className="item add" onClick={() => setDraft({ name: "", admin: false, special: false })}>
                <i className="dot plus">+</i><span className="name">Новый тег</span>
              </button>
            )}
            {draft && (
              <div className="tag-new">
                <input className="input" autoFocus placeholder="Название тега" maxLength={32} value={draft.name}
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                  onKeyDown={(e) => { if (e.key === "Enter" && draft.name.trim()) create(); }} />
                <label className={owner ? "" : "off"} title={owner ? "" : "права тегу даёт только владелец"}>
                  <Shield /><span>Редактирование портала<small>группы, топики, теги, приглашения</small></span>
                  <Toggle on={draft.admin} onChange={(v) => owner && setDraft({ ...draft, admin: v })} />
                </label>
                <label className={owner ? "" : "off"} title={owner ? "" : "права тегу даёт только владелец"}>
                  <Lock /><span>Второй уровень доступа<small>взять тег можно только по QR второго уровня</small></span>
                  <Toggle on={draft.special} onChange={(v) => owner && setDraft({ ...draft, special: v })} />
                </label>
                <div className="row-btns">
                  <button className="btn flat" onClick={() => setDraft(null)}>Отмена</button>
                  <button className="btn" disabled={!draft.name.trim()} onClick={create}>Создать</button>
                </div>
              </div>
            )}
          </div>
        </Menu>
      )}
    </>
  );
}
