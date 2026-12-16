import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { api, qs } from "../api";
import { Emojify } from "../emoji";
import { useStore } from "../store";
import type { ChatSummary, Message, UserBrief } from "../types";
import { listTime, preview } from "../util";
import { CompanySwitcher } from "./Companies";
import { NewGroupDialog } from "./editors";
import { UserTags } from "./Tags";
import { Back, Close, Lock, Plus, Search, Settings, Shield, Trash } from "./Icons";
import { Avatar, Menu, MenuItem, Modal, ask, toast, useLongPress, useWide } from "./ui";

export function chatAvatar(c: ChatSummary, size = 52) {
  const assistants = useStore.getState().company?.assistants || {};
  if (c.kind === "assistant" && c.peer && "assistant_level" in c.peer) {
    const level = c.peer.assistant_level ?? 1;
    const a = assistants[String(level)];
    return <Avatar id={`a${level}`} name={c.title} emoji={c.icon || a?.emoji || "🤖"} size={size} locked={level > 1} classic />;
  }
  if (c.kind === "service") return <Avatar id="service" name="С" emoji="🔔" size={size} />;
  if (c.kind === "group") return <Avatar id={`g${c.id}`} name={c.title} size={size} emoji={c.icon || undefined} />;
  const peer = c.peer && "id" in c.peer ? c.peer : null;
  const online = useStore.getState().online[peer?.id ?? -1];
  return <Avatar id={peer?.id ?? c.id} name={c.title} size={size} online={online} />;
}

function ChatRow({ c, active }: { c: ChatSummary; active: boolean }) {
  const nav = useNavigate();
  useStore((s) => s.online); // перерисовка при смене «в сети»
  const lm = c.last_message;
  const owner = useStore((s) => s.me?.role === "owner");
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const press = useLongPress((x, y) => owner && c.removable && setMenu({ x, y }));
  async function removeGroup() {
    setMenu(null);
    if (!await ask(`Удалить группу «${c.title}» со всеми топиками, сообщениями и файлами? Это нельзя отменить.`)) return;
    try {
      await api.del(`/api/admin/groups/${c.id}`);
      await useStore.getState().loadChats();
      if (active) nav("/");
      toast("Группа удалена");
    } catch (err) {
      toast((err as Error).message);
    }
  }
  async function hide(e: React.MouseEvent) {
    e.stopPropagation();
    try {
      await api.post(`/api/chats/${c.id}/hide`);
      await useStore.getState().loadChats();
      if (active) nav("/");
      toast("Переписка скрыта у вас. Вернётся, когда придёт новое сообщение");
    } catch (err) {
      toast((err as Error).message);
    }
  }
  return (
    <div className={`row ${active ? "active" : ""}`} onClick={() => nav(`/chat/${c.id}`)} {...(owner && c.removable ? press : {})}>
      {menu && (
        // меню рисуется поверх (портал), но события React всплывают к строке — не открывать чат по клику в меню
        <span onClick={(e) => e.stopPropagation()} onContextMenu={(e) => e.stopPropagation()}>
          <Menu x={menu.x} y={menu.y} onClose={() => setMenu(null)}>
            <MenuItem icon={<Trash />} danger onClick={removeGroup}>Удалить группу</MenuItem>
          </Menu>
        </span>
      )}
      {chatAvatar(c)}
      <div className="body">
        <div className="line">
          <span className="name">
            {(c.kind === "group" || c.kind === "assistant") && c.level > 1 && <Lock width={14} height={14} />}
            <Emojify text={c.title} />
            {c.kind === "dm" && c.peer && "id" in c.peer ? <UserTags department={c.peer.department} tags={c.peer.tags} small /> : null}
          </span>
          <span className="meta">{listTime(lm?.created_at)}</span>
          {c.kind === "dm" && <button className="row-x" title="Скрыть переписку у себя" onClick={hide}><Close width={14} /></button>}
        </div>
        <div className="line">
          <span className="sub">
            {lm ? (
              <>
                {lm.sender && c.kind === "group" ? `${lm.sender}: ` : ""}
                <Emojify text={preview(lm.kind, lm.text)} />
              </>
            ) : c.kind === "assistant" ? "Напишите задачу" : "Нет сообщений"}
          </span>
          {c.unread > 0 && <span className="badge">{c.unread}</span>}
        </div>
      </div>
    </div>
  );
}

function Directory({ onClose }: { onClose: () => void }) {
  const nav = useNavigate();
  const [users, setUsers] = useState<UserBrief[] | null>(null);
  const [q, setQ] = useState("");
  useEffect(() => {
    api.get<UserBrief[]>("/api/users").then(setUsers).catch(() => setUsers([]));
  }, []);
  const shown = (users || []).filter((u) => `${u.name} ${u.department || ""}`.toLowerCase().includes(q.toLowerCase()));
  async function open(u: UserBrief) {
    try {
      const r = await api.post<{ chat_id: number }>(`/api/dm/${u.id}`);
      await useStore.getState().loadChats();
      onClose();
      nav(`/chat/${r.chat_id}`);
    } catch (e) {
      toast((e as Error).message);
    }
  }
  return (
    <>
      <div className="header">
        <button className="icon-btn" onClick={onClose}><Back /></button>
        <div className="search-box"><Search width={18} /><input placeholder="Найти сотрудника" value={q} onChange={(e) => setQ(e.target.value)} autoFocus /></div>
      </div>
      <div className="list">
        <div className="section">Сотрудники</div>
        {shown.map((u) => (
          <div key={u.id} className="row" onClick={() => open(u)}>
            <Avatar id={u.id} name={u.name} size={44} online={u.online} />
            <div className="body">
              <div className="name">{u.name}</div>
              <div className="sub"><UserTags department={u.department} tags={u.tags} small />{u.phone && <span className="phone"> {u.phone}</span>}</div>
            </div>
          </div>
        ))}
        {users && !shown.length && <p className="hint center">Никого не нашли</p>}
      </div>
    </>
  );
}

function SearchResults({ q }: { q: string }) {
  const nav = useNavigate();
  const chats = useStore((s) => s.chats);
  const [found, setFound] = useState<Message[] | null>(null);
  useEffect(() => {
    if (q.trim().length < 2) {
      setFound(null);
      return;
    }
    const t = window.setTimeout(() => {
      api.get<Message[]>(`/api/search${qs({ q })}`).then(setFound).catch(() => setFound([]));
    }, 300);
    return () => window.clearTimeout(t);
  }, [q]);
  const titles = useMemo(() => Object.fromEntries(chats.map((c) => [c.id, c.title])), [chats]);
  if (!found) return null;
  return (
    <>
      <div className="section">Сообщения</div>
      {found.map((m) => (
        <div key={m.id} className="row" onClick={() => nav(`/chat/${m.chat_id}${qs({ topic: m.topic_id, msg: m.id })}`)}>
          <Avatar id={m.sender?.id ?? 0} name={m.sender?.name || "?"} size={44} />
          <div className="body">
            <div className="line"><span className="name">{titles[m.chat_id] || "Чат"}</span><span className="meta">{listTime(m.created_at)}</span></div>
            <div className="sub">{m.sender?.name}: {preview(m.kind, m.text)}</div>
          </div>
        </div>
      ))}
      {!found.length && <p className="hint center">Ничего не нашли</p>}
    </>
  );
}

export default function Sidebar() {
  const nav = useNavigate();
  const loc = useLocation();
  const { chats, me, loginCode } = useStore();
  const [mode, setMode] = useState<"list" | "directory">("list");
  const [q, setQ] = useState("");
  const [newGroup, setNewGroup] = useState(false);
  const activeId = Number(loc.pathname.match(/^\/chat\/(\d+)/)?.[1] || 0);
  const wide = useWide();
  const rail = wide && mode === "list" && chats.some((c) => c.id === activeId && c.kind === "group");
  // плавный переход между полосой аватарок и полным списком
  const [anim, setAnim] = useState("");
  const wasRail = useRef(rail);
  useEffect(() => {
    if (wasRail.current === rail) return;
    wasRail.current = rail;
    setAnim(rail ? "collapsing" : "expanding");
    const t = window.setTimeout(() => setAnim(""), 360);
    return () => window.clearTimeout(t);
  }, [rail]);

  if (mode === "directory") return <aside className="sidebar"><Directory onClose={() => setMode("list")} /></aside>;

  if (rail) {
    return (
      <aside className={`sidebar rail ${anim}`}>
        <div className="header">
          <button className="icon-btn" onClick={() => nav("/")} title="Все чаты и поиск"><Search /></button>
        </div>
        <div className="list">
          {chats.map((c) => (
            <div key={c.id} className={`rail-item ${c.id === activeId ? "active" : ""}`} title={c.title} onClick={() => nav(`/chat/${c.id}`)}>
              {chatAvatar(c, 48)}
              {c.unread > 0 && <span className="badge">{c.unread}</span>}
            </div>
          ))}
        </div>
      </aside>
    );
  }

  const filtered = q ? chats.filter((c) => c.title.toLowerCase().includes(q.toLowerCase())) : chats;
  const pinned = filtered.filter((c) => c.pinned);
  const rest = filtered.filter((c) => !c.pinned);
  return (
    <aside className={`sidebar ${anim}`} style={{ position: "relative" }}>
      <div className="header">
        <CompanySwitcher />
        <button className="icon-btn" onClick={() => nav("/settings")} title="Настройки"><Settings /></button>
        <div className="search-box">
          <Search width={18} />
          <input placeholder="Поиск" value={q} onChange={(e) => setQ(e.target.value)} />
          {q && <button className="icon-btn" style={{ width: 28, height: 28 }} onClick={() => setQ("")}><Close width={16} /></button>}
        </div>
        {me && me.admin && (
          <button className="icon-btn" onClick={() => nav("/admin")} title="Администрирование"><Shield /></button>
        )}
      </div>
      <div className="list">
        {pinned.map((c) => <ChatRow key={c.id} c={c} active={c.id === activeId} />)}
        {!q && me?.role === "owner" && (
          <button className="row add-row" onClick={() => setNewGroup(true)}>
            <span className="add-circle"><Plus /></span><span className="add-label">Создать группу</span>
          </button>
        )}
        {!q && <div className="section">Личные чаты</div>}
        {!q && (
          <button className="row add-row" onClick={() => setMode("directory")}>
            <span className="add-circle"><Plus /></span><span className="add-label">Новый чат</span>
          </button>
        )}
        {rest.map((c) => <ChatRow key={c.id} c={c} active={c.id === activeId} />)}
        {q && <SearchResults q={q} />}
        <div style={{ height: 16 }} />
      </div>
      {newGroup && <NewGroupDialog onClose={() => setNewGroup(false)} onDone={async (id) => {
        setNewGroup(false);
        await useStore.getState().loadChats();
        nav(`/chat/${id}`);
      }} />}
      {loginCode && (
        <Modal title="Вход с нового устройства" onClose={() => useStore.setState({ loginCode: null })}
               actions={<button className="btn" onClick={() => useStore.setState({ loginCode: null })}>Понятно</button>}>
          <p>Код для входа: <b style={{ fontSize: 22, letterSpacing: 4 }}>{loginCode.code}</b></p>
          <p className="hint">Устройство: {loginCode.user_agent || "неизвестно"}, IP {loginCode.ip}. Если входите не вы — никому не сообщайте код.</p>
        </Modal>
      )}
    </aside>
  );
}
