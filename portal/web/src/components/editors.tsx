import { useState } from "react";

import { api } from "../api";
import { Emoji } from "../emoji";
import { useStore } from "../store";
import EmojiPicker from "./EmojiPicker";
import { Smile } from "./Icons";
import { Modal, Toggle, toast } from "./ui";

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
}

export function TagPicker({ label, value, options, onChange }: { label: string; value: string[]; options: string[]; onChange: (v: string[]) => void }) {
  return (
    <>
      <label className="field-label">{label}</label>
      <div className="chips">
        {options.map((t) => (
          <button key={t} className={`chip ${value.includes(t) ? "on" : ""}`}
            onClick={() => onChange(value.includes(t) ? value.filter((x) => x !== t) : [...value, t])}>{t}</button>
        ))}
      </div>
    </>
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
export function TopicEditor({ groupId, topic, onDone, onClose }: {
  groupId: number; topic: TopicFields; onDone: () => void; onClose: () => void;
}) {
  const company = useStore((s) => s.company);
  const tags = [...(company?.special_tags || []), ...(company?.departments || [])];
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
    if (!t.id || !window.confirm(`Удалить топик «${t.title}» вместе со всеми сообщениями и файлами? Это нельзя отменить.`)) return;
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
      {t.id && <button className="btn flat" style={{ color: "var(--danger)", marginRight: "auto" }} onClick={remove}>Удалить</button>}
      <button className="btn flat" onClick={onClose}>Отмена</button>
      <button className="btn" disabled={!t.title?.trim()} onClick={save}>Сохранить</button>
    </>}>
      <label className="field-label">Эмодзи и название</label>
      <EmojiTitle icon={t.icon || ""} title={t.title || ""} onIcon={(icon) => setT({ ...t, icon })} onTitle={(title) => setT({ ...t, title })} />
      {!t.id || t.dept == null ? (
        <div className="kv" style={{ padding: "12px 0 0" }}>
          <div className="body">Топик отдела<small>цветной шарик и тег с таким же названием — сотрудники выбирают его себе</small></div>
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
      <div className="kv" style={{ padding: "12px 0 0" }}>
        <div className="body">Здесь отвечает ИИ помощник</div>
        <Toggle on={!!t.assistant} onChange={(v) => setT({ ...t, assistant: v })} />
      </div>
      <TagPicker label="Писать могут только (пусто — все)" value={t.write_tags || []} options={tags} onChange={(v) => setT({ ...t, write_tags: v })} />
      <TagPicker label="Приём документов: сообщения видят только автор и (пусто — обычный топик)" value={t.inbox_tags || []} options={tags} onChange={(v) => setT({ ...t, inbox_tags: v })} />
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
