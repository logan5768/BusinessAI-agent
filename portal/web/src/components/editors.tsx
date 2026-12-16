import { useState } from "react";

import { api } from "../api";
import { Emoji } from "../emoji";
import { useStore } from "../store";
import EmojiPicker from "./EmojiPicker";
import { Check, Down, Smile } from "./Icons";
import { useTagColor } from "./Tags";
import { Modal, Toggle, ask, toast } from "./ui";

export interface TopicFields {
  id?: number;
  title?: string;
  icon?: string | null;
  write_tags?: string[];
  inbox_tags?: string[];
  assistant?: boolean;
  loud?: boolean;
  pinned?: boolean;
  dept?: number | null;
  department?: boolean;
  system?: string | null;
}

/** Выбор нескольких тегов — свёрнутым списком: в строке видно, что выбрано, теги — по нажатию. */
export function TagPicker({ label, value, options, onChange, empty = "все", hint }: {
  label: string; value: string[]; options: string[]; onChange: (v: string[]) => void; empty?: string; hint?: string;
}) {
  const [open, setOpen] = useState(false);
  const color = useTagColor();
  const shown = !value.length ? empty : value.length <= 2 ? value.join(", ") : `${value.slice(0, 2).join(", ")} и ещё ${value.length - 2}`;
  return (
    <div className="multi-pick">
      <button type="button" className={`multi-head ${open ? "open" : ""}`} onClick={() => setOpen(!open)}>
        <span className="multi-label">{label}{hint && value.length > 0 && <small>{hint}</small>}</span>
        <span className={`multi-value ${value.length ? "" : "muted"}`}>{shown}</span>
        <Down width={18} className="multi-chev" />
      </button>
      {open && (
        <div className="multi-list">
          {options.map((t) => {
            const on = value.includes(t);
            return (
              <button type="button" key={t} className={`multi-item ${on ? "on" : ""}`}
                onClick={() => onChange(on ? value.filter((x) => x !== t) : [...value, t])}>
                <i className="dept-dot" style={{ "--c": color(t) } as React.CSSProperties} />
                <span>{t}</span>
                {on && <Check width={18} />}
              </button>
            );
          })}
          {value.length > 0 && <button type="button" className="multi-item clear" onClick={() => onChange([])}>Сбросить — {empty}</button>}
        </div>
      )}
    </div>
  );
}

/** Эмодзи (кнопка с клавиатурой эмодзи — работает и на компьютере) и название. */
function EmojiTitle({ icon, title, onIcon, onTitle, placeholder }: {
  icon: string; title: string; onIcon: (v: string) => void; onTitle: (v: string) => void; placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <div style={{ display: "flex", gap: 8 }}>
        <button type="button" className={`emoji-field ${open ? "on" : ""}`} title="Выбрать эмодзи" onClick={() => setOpen(!open)}>
          {icon ? <Emoji e={icon} size={28} /> : <Smile width={24} />}
        </button>
        <input className="input" value={title} maxLength={80} placeholder={placeholder}
               onChange={(e) => onTitle(e.target.value)} autoFocus />
      </div>
      {open && (
        <>
          <div className="emoji-pop"><EmojiPicker fit onSelect={(e) => { onIcon(e); setOpen(false); }} /></div>
          {icon && <button type="button" className="btn flat" onClick={() => { onIcon(""); setOpen(false); }}>Без эмодзи</button>}
        </>
      )}
    </>
  );
}

/** Создание и правка топика (администратор). Сохраняет сам; onDone — после сохранения или удаления. */
export function TopicEditor({ groupId, topic, onDone, onClose, level = 1 }: {
  groupId: number; topic: TopicFields; onDone: () => void; onClose: () => void; level?: number;
}) {
  const company = useStore((s) => s.company);
  const tags = (company?.departments || []);
  const [t, setT] = useState<TopicFields>({ write_tags: [], inbox_tags: [], assistant: false, loud: false, ...topic });

  async function save() {
    try {
      const body = { title: t.title, icon: t.icon || "", write_tags: t.write_tags, inbox_tags: t.inbox_tags,
                     assistant: t.assistant, loud: t.loud, pinned: t.pinned, department: t.department || undefined };
      if (t.id) await api.patch(`/api/admin/topics/${t.id}`, body);
      else await api.post(`/api/admin/groups/${groupId}/topics`, body);
      onDone();
    } catch (e) {
      toast((e as Error).message);
    }
  }
  async function remove() {
    if (!t.id || !await ask(`Удалить топик «${t.title}» вместе со всеми сообщениями и файлами? Это нельзя отменить.`)) return;
    try {
      await api.del(`/api/admin/topics/${t.id}`);
      toast("Топик удалён");
      onDone();
    } catch (e) {
      toast((e as Error).message);
    }
  }

  return (
    <Modal title={t.id ? "Топик" : "Новый топик"} onClose={onClose} actions={<>
      {t.id && !t.system && <button className="btn flat" style={{ color: "var(--danger)", marginRight: "auto" }} onClick={remove}>Удалить</button>}
      <button className="btn flat" onClick={onClose}>Отмена</button>
      <button className="btn" disabled={!t.title?.trim()} onClick={save}>Сохранить</button>
    </>}>
      <label className="field-label">Эмодзи и название</label>
      <EmojiTitle icon={t.icon || ""} title={t.title || ""} onIcon={(icon) => setT({ ...t, icon })} onTitle={(title) => setT({ ...t, title })} />
      {!t.id || t.dept == null ? (
        <div className="kv" style={{ padding: "12px 0 0" }}>
          <div className="body">Топик отдела<small>{level > 1 ? "цветной шарик и тег второго уровня с таким же названием — его выбирают себе, войдя по QR второго уровня"
            : "цветной шарик и тег с таким же названием — сотрудники выбирают его себе"}</small></div>
          <Toggle on={!!t.department} onChange={(v) => setT({ ...t, department: v })} />
        </div>
      ) : <p className="hint">Топик отдела: тег «{t.title}». Название меняется вместе с тегом.</p>}
      <div className="kv" style={{ padding: "12px 0 0" }}>
        <div className="body">Закрепить наверху</div>
        <Toggle on={!!t.pinned} onChange={(v) => setT({ ...t, pinned: v })} />
      </div>
      <div className="kv" style={{ padding: "12px 0 0" }}>
        <div className="body">Оповещения<small>push у всех участников</small></div>
        <Toggle on={!!t.loud} onChange={(v) => setT({ ...t, loud: v })} />
      </div>
      <TagPicker label="Писать могут только" value={t.write_tags || []} options={tags} onChange={(v) => setT({ ...t, write_tags: v })}
        hint="и администраторы" />
      <TagPicker label="Сообщения видят только" value={t.inbox_tags || []} options={tags} onChange={(v) => setT({ ...t, inbox_tags: v })}
        hint="и автор сообщения" />
    </Modal>
  );
}

/** Название и эмодзи группы (администратор). */
export function GroupEditor({ group, onDone, onClose, endpoint, heading, hint }: {
  group: { id: number; title: string; icon?: string | null }; onDone: () => void; onClose: () => void;
  endpoint?: string; heading?: string; hint?: string;
}) {
  const [title, setTitle] = useState(group.title);
  const [icon, setIcon] = useState(group.icon || "");
  async function save() {
    try {
      await api.patch(endpoint || `/api/admin/groups/${group.id}`, { title, icon });
      onDone();
    } catch (e) {
      toast((e as Error).message);
    }
  }
  return (
    <Modal title={heading || "Группа"} onClose={onClose} actions={<>
      <button className="btn flat" onClick={onClose}>Отмена</button>
      <button className="btn" disabled={!title.trim() && !endpoint} onClick={save}>Сохранить</button>
    </>}>
      <label className="field-label">Эмодзи и название</label>
      <EmojiTitle icon={icon} title={title} onIcon={setIcon} onTitle={setTitle} />
      <p className="hint">{hint || "Без эмодзи у группы — буквы названия на цветном круге."}</p>
    </Modal>
  );
}

/** Новая группа (только владелец): название и кто участвует. onDone получает id созданной группы. */
export function NewGroupDialog({ onClose, onDone }: { onClose: () => void; onDone: (id: number) => void }) {
  const [title, setTitle] = useState("");
  const [level, setLevel] = useState(1);
  async function create() {
    try {
      const g = await api.post<{ id: number }>("/api/admin/groups", { title, level });
      onDone(g.id);
    } catch (e) {
      toast((e as Error).message);
    }
  }
  return (
    <Modal title="Новая группа" onClose={onClose} actions={<>
      <button className="btn flat" onClick={onClose}>Отмена</button>
      <button className="btn" disabled={!title.trim()} onClick={create}>Создать</button>
    </>}>
      <label className="field-label">Название</label>
      <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
      <label className="field-label">Кто участвует</label>
      <div className="chips">
        <button className={`chip ${level === 1 ? "on" : ""}`} onClick={() => setLevel(1)}>Все сотрудники</button>
        <button className={`chip ${level === 2 ? "on" : ""}`} onClick={() => setLevel(2)}>Только второй уровень</button>
      </div>
    </Modal>
  );
}
