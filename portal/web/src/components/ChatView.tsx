import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";

import { api, qs } from "../api";
import { key, useStore } from "../store";
import type { Attachment, ChatDetail, ChatSummary, Message, Topic, UserBrief } from "../types";
import { dayLabel, lastSeen, listTime, plural, preview, sameDay } from "../util";
import { chatAvatar } from "./Sidebar";
import Composer from "./Composer";
import {
  Back, Bell, BellOff, Close, Copy, Down, Download, Edit, Forward, Pin, Plus, Reply, Trash, Up, Users,
} from "./Icons";
import { Emoji, Emojify } from "../emoji";
import EmojiPicker from "./EmojiPicker";
import Calendar, { eventWhen } from "./Calendar";
import { GroupEditor, TopicEditor } from "./editors";
import { UserTags, useTagColor } from "./Tags";
import MessageItem from "./MessageItem";
import { Avatar, Menu, MenuItem, Modal, Spinner, TopicIcon, ask, toast, useLongPress, useWide } from "./ui";

const EMPTY: Message[] = [];

function topicIcon(t: Topic, size: number, level: number) {
  const emoji = useStore.getState().company?.assistants?.[String(level)]?.emoji;
  return <TopicIcon topic={t} size={size} assistantEmoji={emoji} level={level} />;
}

async function setPush(chatId: number, topicId: number | null, push: boolean) {
  try {
    await api.put(`/api/chats/${chatId}/notify`, { topic_id: topicId, push });
    await useStore.getState().loadChat(chatId);
    toast(push ? "Уведомления включены" : "Уведомления выключены");
  } catch (e) {
    toast((e as Error).message);
  }
}

interface Drag {
  draggable: boolean;
  dragging: boolean;
  onStart: () => void;
  onOver: () => void;
  onEnd: () => void;
}

function TopicRow({ chat, t, active, onMenu, drag }: {
  chat: ChatDetail; t: Topic; active?: boolean; onMenu: (t: Topic, x: number, y: number) => void; drag?: Drag;
}) {
  const nav = useNavigate();
  const press = useLongPress((x, y) => onMenu(t, x, y));
  return (
    <div className={`row ${active ? "active" : ""} ${drag?.dragging ? "dragging" : ""}`} style={{ margin: 0, borderRadius: 0 }}
      onClick={() => nav(`/chat/${chat.id}?topic=${t.id}`)} {...press}
      draggable={drag?.draggable}
      onDragStart={drag ? (e) => { e.dataTransfer.effectAllowed = "move"; drag.onStart(); } : undefined}
      onDragOver={drag ? (e) => { e.preventDefault(); drag.onOver(); } : undefined}
      onDrop={drag ? (e) => e.preventDefault() : undefined}
      onDragEnd={drag?.onEnd}>
      {topicIcon(t, 44, chat.level)}
      <div className="body">
        <div className="line">
          <span className="name"><Emojify text={t.title} />{!t.push && <BellOff width={13} className="muted" />}</span>
          {t.last_message && <span className="meta">{listTime(t.last_message.created_at)}</span>}
        </div>
        {t.last_message && (
          <div className="line">
            <span className="sub">
              {t.last_message.sender ? <b className="sub-sender">{t.last_message.sender}: </b> : null}
              <Emojify text={preview(t.last_message.kind, t.last_message.text)} />
            </span>
          </div>
        )}
      </div>
      {t.unread > 0 ? <span className={`badge ${t.push ? "" : "quiet"}`}>{t.unread}</span>
        : t.pinned && <Pin width={16} className="muted" style={{ flexShrink: 0 }} />}
    </div>
  );
}

/** Топики группы. pane — колонка рядом с открытым топиком (десктоп), active — открытый топик (0 — календарь). */
function TopicList({ chat, pane, active }: { chat: ChatDetail; pane?: boolean; active?: number | null }) {
  const myDept = useStore((s) => s.me?.department);
  const tagColor = useTagColor();
  const today = new Date().toDateString();
  const todayMine = (chat.mine_events || []).find((e) => new Date(e.starts_at).toDateString() === today);
  const shown = todayMine || chat.next_event;
  const nav = useNavigate();
  const [menu, setMenu] = useState<{ t: Topic; x: number; y: number } | null>(null);
  const [editTopic, setEditTopic] = useState<Topic | Record<string, never> | null>(null);
  const [editGroup, setEditGroup] = useState(false);
  const reload = () => useStore.getState().loadChat(chat.id).then(() => useStore.getState().loadChats());
  // порядок топиков задаёт администратор перетаскиванием (на телефоне — «Выше» / «Ниже» в меню); он общий для всех
  const [order, setOrder] = useState<number[] | null>(null);
  const [dragId, setDragId] = useState<number | null>(null);
  const topics = order ? order.map((id) => chat.topics.find((t) => t.id === id)).filter((t): t is Topic => !!t) : chat.topics;
  async function saveOrder(ids: number[]) {
    setOrder(ids);
    try {
      await api.put(`/api/admin/groups/${chat.id}/topics/order`, { ids });
      await reload();
    } catch (e) {
      toast((e as Error).message);
    }
    setOrder(null);
  }
  function moveOver(targetId: number) {
    if (dragId == null || dragId === targetId) return;
    const ids = topics.map((t) => t.id);
    const from = ids.indexOf(dragId), to = ids.indexOf(targetId);
    if (topics[from].pinned !== topics[to].pinned) return;   // закреплённые всегда сверху
    ids.splice(to, 0, ...ids.splice(from, 1));
    setOrder(ids);
  }
  function endDrag() {
    const ids = topics.map((t) => t.id);
    setDragId(null);
    if (ids.join() !== chat.topics.map((t) => t.id).join()) saveOrder(ids);
    else setOrder(null);
  }
  function step(t: Topic, dir: -1 | 1) {
    const ids = chat.topics.map((x) => x.id);
    const i = ids.indexOf(t.id), j = i + dir;
    if (j < 0 || j >= ids.length || chat.topics[j].pinned !== t.pinned) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    setMenu(null);
    saveOrder(ids);
  }
  const act = async (fn: () => Promise<unknown>, ok?: string) => {
    setMenu(null);
    try {
      await fn();
      await reload();
      if (ok) toast(ok);
    } catch (e) {
      toast((e as Error).message);
    }
  };
  return (
    <>
      <div className="header">
        <button className="icon-btn" onClick={() => nav("/")}><Back /></button>
        {chatAvatar(chat, 40)}
        <div className={`title ${chat.can_manage ? "editable" : ""}`} title={chat.can_manage ? "Изменить название и эмодзи группы" : undefined}
             onClick={chat.can_manage ? () => setEditGroup(true) : undefined}>
          <b className="name"><span className="t"><Emojify text={chat.title} /></span>{chat.can_manage && <Edit className="title-edit" />}</b>
          <small>{plural(chat.members, ["участник", "участника", "участников"])}</small>
        </div>
        {chat.can_manage && (
          <button className="icon-btn" title="Новый топик" onClick={() => setEditTopic({})}>
            <span className="new-topic"><i className="dept-dot" style={{ "--c": "#9aa3ad" } as React.CSSProperties} /></span>
          </button>
        )}
        <MembersButton chatId={chat.id} />
      </div>
      <div className="page">
        <div className="page-inner">
          <div className="card-box">
            <div className={`row cal-row ${pane && active === 0 ? "active" : ""}`} style={{ margin: 0, borderRadius: 0 }} onClick={() => nav(`/chat/${chat.id}?calendar=1`)}>
              <div className={`topic-icon ${todayMine ? "cal-today" : ""}`} style={{ width: 44, height: 44, "--c": tagColor(myDept || "") } as React.CSSProperties}
                title={todayMine ? "Сегодня есть событие вашего отдела" : undefined}>
                <span className="cal-emoji"><Emoji e="📅" size={32} /></span>
                {todayMine && <i className="cal-bang">!</i>}
              </div>
              <div className="body">
                <div className="line"><span className="name">Календарь</span></div>
                <div className="line"><span className="sub">
                  {shown ? <><b className="sub-sender" style={todayMine ? { color: tagColor(myDept || "") } : undefined}>{eventWhen(shown)}: </b><Emojify text={shown.title} /></> : "Ближайших событий нет"}
                </span></div>
              </div>
            </div>
            {topics.map((t) => <TopicRow key={t.id} chat={chat} t={t} active={pane && active === t.id} onMenu={(tt, x, y) => setMenu({ t: tt, x, y })}
              drag={chat.can_manage ? { draggable: true, dragging: dragId === t.id, onStart: () => setDragId(t.id),
                                         onOver: () => moveOver(t.id), onEnd: endDrag } : undefined} />)}
          </div>
          {chat.can_manage && !pane && <p className="hint center">Порядок топиков меняется перетаскиванием — он одинаковый у всех. Чтобы закрепить, изменить или удалить топик — нажмите на него правой кнопкой или удерживайте.</p>}
        </div>
      </div>
      {menu && (
        <Menu x={menu.x} y={menu.y} onClose={() => setMenu(null)}>
          {chat.can_manage && (
            <MenuItem icon={<Pin />} onClick={() => act(() => api.patch(`/api/admin/topics/${menu.t.id}`, { pinned: !menu.t.pinned }),
              menu.t.pinned ? "Топик откреплён" : "Топик закреплён")}>{menu.t.pinned ? "Открепить" : "Закрепить наверху"}</MenuItem>
          )}
          {chat.can_manage && (() => {
            const i = chat.topics.findIndex((x) => x.id === menu.t.id);
            const up = i > 0 && chat.topics[i - 1].pinned === menu.t.pinned;
            const down = i < chat.topics.length - 1 && chat.topics[i + 1].pinned === menu.t.pinned;
            return <>
              {up && <MenuItem icon={<Up />} onClick={() => step(menu.t, -1)}>Выше</MenuItem>}
              {down && <MenuItem icon={<Down />} onClick={() => step(menu.t, 1)}>Ниже</MenuItem>}
            </>;
          })()}
          <MenuItem icon={menu.t.push ? <BellOff /> : <Bell />} onClick={() => { setMenu(null); setPush(chat.id, menu.t.id, !menu.t.push); }}>
            {menu.t.push ? "Выключить уведомления" : "Включить уведомления"}
          </MenuItem>
          {chat.can_manage && <MenuItem icon={<Edit />} onClick={() => { setEditTopic(menu.t); setMenu(null); }}>Изменить</MenuItem>}
          {chat.can_manage && !menu.t.system && (
            <MenuItem danger icon={<Trash />} onClick={async () => {
              const t = menu.t;
              setMenu(null);
              if (await ask(`Удалить топик «${t.title}» вместе со всеми сообщениями и файлами? Это нельзя отменить.`))
                act(() => api.del(`/api/admin/topics/${t.id}`), "Топик удалён");
            }}>Удалить</MenuItem>
          )}
        </Menu>
      )}
      {editTopic && <TopicEditor groupId={chat.id} level={chat.level} topic={editTopic} onClose={() => setEditTopic(null)}
                                 onDone={() => { setEditTopic(null); reload(); }} />}
      {editGroup && <GroupEditor group={chat} onClose={() => setEditGroup(false)} onDone={() => { setEditGroup(false); reload(); }} />}
    </>
  );
}

function MembersButton({ chatId }: { chatId: number }) {
  const [list, setList] = useState<UserBrief[] | null>(null);
  const nav = useNavigate();
  const me = useStore((s) => s.me);
  async function dm(u: UserBrief) {
    if (u.assistant || u.id === me?.id) return;
    const r = await api.post<{ chat_id: number }>(`/api/dm/${u.id}`);
    await useStore.getState().loadChats();
    setList(null);
    nav(`/chat/${r.chat_id}`);
  }
  return (
    <>
      <button className="icon-btn" title="Участники" onClick={() => api.get<UserBrief[]>(`/api/chats/${chatId}/members`).then(setList)}><Users /></button>
      {list && (
        <Modal title={`Участники: ${list.length}`} onClose={() => setList(null)}>
          {list.map((u) => (
            <div key={u.id} className="row" style={{ margin: 0 }} onClick={() => dm(u)}>
              <Avatar id={u.id} name={u.name} size={40} online={u.online} />
              <div className="body">
                <div className="name">{u.name}</div>
                <div className="sub">{u.assistant ? "ИИ помощник" : <UserTags department={u.department} tags={u.tags} small />}</div>
              </div>
            </div>
          ))}
        </Modal>
      )}
    </>
  );
}

function ForwardDialog({ msg, onClose }: { msg: Message; onClose: () => void }) {
  const chats = useStore((s) => s.chats).filter((c) => c.kind !== "service");
  const [group, setGroup] = useState<ChatDetail | null>(null);
  const nav = useNavigate();
  async function send(chatId: number, topicId: number | null) {
    try {
      await api.post(`/api/messages/${msg.id}/forward`, { chat_id: chatId, topic_id: topicId });
      onClose();
      toast("Переслано");
      nav(`/chat/${chatId}${qs({ topic: topicId })}`);
    } catch (e) {
      toast((e as Error).message);
    }
  }
  async function pick(c: ChatSummary) {
    if (c.kind === "group") setGroup(await useStore.getState().loadChat(c.id));
    else send(c.id, null);
  }
  return (
    <Modal title={group ? `${group.title}: топик` : "Переслать в…"} onClose={onClose}>
      {group
        ? group.topics.filter((t) => t.can_write).map((t) => (
            <div key={t.id} className="row" style={{ margin: 0 }} onClick={() => send(group.id, t.id)}>
              {topicIcon(t, 36, group.level)}<div className="body"><div className="name">{t.title}</div></div>
            </div>
          ))
        : chats.map((c) => (
            <div key={c.id} className="row" style={{ margin: 0 }} onClick={() => pick(c)}>
              {chatAvatar(c, 40)}<div className="body"><div className="name">{c.title}</div></div>
            </div>
          ))}
    </Modal>
  );
}

function Lightbox({ items, index, onClose }: { items: Attachment[]; index: number; onClose: () => void }) {
  const [i, setI] = useState(index);
  const a = items[i];
  useEffect(() => {
    const keys = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowRight") setI((x) => Math.min(items.length - 1, x + 1));
      if (e.key === "ArrowLeft") setI((x) => Math.max(0, x - 1));
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, [items.length, onClose]);
  return (
    <div className="lightbox" onClick={onClose}>
      <div className="lb-top" onClick={(e) => e.stopPropagation()}>
        {items.length > 1 && <span style={{ color: "#fff", alignSelf: "center", marginRight: "auto", paddingLeft: 8 }}>{i + 1} из {items.length}</span>}
        <a className="icon-btn" href={`${a.url}?download=1`} download={a.filename}><Download /></a>
        <button className="icon-btn" onClick={onClose}><Close /></button>
      </div>
      <div className="lb-body" onClick={(e) => {
        if (items.length < 2) return;
        e.stopPropagation();
        const half = (e.currentTarget as HTMLElement).clientWidth / 2;
        setI((x) => (e.clientX > half ? Math.min(items.length - 1, x + 1) : Math.max(0, x - 1)));
      }}>
        {a.kind === "video" ? <video src={a.url} controls autoPlay playsInline onClick={(e) => e.stopPropagation()} /> : <img src={a.url} alt="" />}
      </div>
    </div>
  );
}

function PinnedBar({ pins, onJump, onUnpin }: { pins: Message[]; onJump: (id: number) => void; onUnpin?: (id: number) => void }) {
  const [idx, setIdx] = useState(0);
  if (!pins.length) return null;
  const p = pins[idx % pins.length];
  return (
    <div className="pinned-bar" onClick={() => { onJump(p.id); setIdx(idx + 1); }}>
      <Pin width={18} className="muted" />
      <div className="pb"><b>Закреплено{pins.length > 1 ? ` ${(idx % pins.length) + 1}/${pins.length}` : ""}</b><span>{preview(p.kind, p.text)}</span></div>
      {onUnpin && (
        <button className="icon-btn" title="Открепить" onClick={(e) => { e.stopPropagation(); onUnpin(p.id); }}><Close width={18} /></button>
      )}
    </div>
  );
}

function Conversation({ chat, topic, forum }: { chat: ChatDetail; topic: Topic | null; forum?: boolean }) {
  const nav = useNavigate();
  const [params, setParams] = useSearchParams();
  const me = useStore((s) => s.me)!;
  const k = key(chat.id, topic?.id);
  const messages = useStore((s) => s.messages[k]) || EMPTY;
  const hasMore = useStore((s) => s.hasMore[k]);
  const peerRead = useStore((s) => s.peerRead[k] || 0);
  const typing = useStore((s) => s.typing[k]);
  const online = useStore((s) => s.online);
  const reactions = useStore((s) => s.reactions);
  const scroller = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const prevHeight = useRef<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [menu, setMenu] = useState<{ m: Message; x: number; y: number } | null>(null);
  const [replyTo, setReplyTo] = useState<Message | null>(null);
  const [editing, setEditing] = useState<Message | null>(null);
  const [forwarding, setForwarding] = useState<Message | null>(null);
  const [reactPick, setReactPick] = useState<Message | null>(null);
  const [look, setLook] = useState(false);
  const [lightbox, setLightbox] = useState<{ items: Attachment[]; index: number } | null>(null);
  const [highlight, setHighlight] = useState(0);
  const [showJump, setShowJump] = useState(false);
  const [pins, setPins] = useState<Message[]>([]);
  const [, tick] = useState(0);
  const topicId = topic?.id ?? null;

  // «Ответить лично»: личный чат с автором, его сообщение — цитатой в поле ввода
  async function replyPrivately(m: Message) {
    setMenu(null);
    try {
      const r = await api.post<{ chat_id: number }>(`/api/dm/${m.sender!.id}`);
      const quote = (m.text || preview(m.kind, m.text)).replace(/\s+/g, " ").slice(0, 160);
      try { sessionStorage.setItem(`draft:${key(r.chat_id, null)}`, `«${quote}» — `); } catch { /* ignore */ }
      await useStore.getState().loadChats();
      nav(`/chat/${r.chat_id}`);
    } catch (e) {
      toast((e as Error).message);
    }
  }
  const react = async (id: number, emoji: string) =>
    useStore.getState().upsertMessage(await api.post<Message>(`/api/messages/${id}/react`, { emoji }));
  const act = async (fn: () => Promise<unknown>, ok?: string) => {
    setMenu(null);
    try {
      await fn();
      if (ok) toast(ok);
    } catch (e) {
      toast((e as Error).message);
    }
  };

  const canPin = (chat.kind !== "group" || me.admin) && !topic?.inbox && chat.kind !== "service";
  const loadPins = useCallback(() => {
    api.get<Message[]>(`/api/chats/${chat.id}/pins${qs({ topic_id: topicId })}`).then(setPins).catch(() => setPins([]));
  }, [chat.id, topicId]);
  useEffect(() => {
    loadPins();
    const onPins = (e: Event) => {
      const d = (e as CustomEvent).detail as { chat_id: number; topic_id: number | null };
      if (d.chat_id === chat.id && (d.topic_id ?? null) === topicId) loadPins();
    };
    window.addEventListener("portal:pins", onPins);
    return () => window.removeEventListener("portal:pins", onPins);
  }, [loadPins, chat.id, topicId]);
  const togglePin = (id: number, pinned: boolean) => act(async () => {
    if (pinned) await api.del(`/api/messages/${id}/pin`);
    else await api.post(`/api/messages/${id}/pin`);
    loadPins();
  }, pinned ? "Откреплено" : "Закреплено");

  const scrollToBottom = useCallback(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, []);

  const jumpTo = useCallback(async (id: number) => {
    const find = () => scroller.current?.querySelector(`[data-mid="${id}"]`);
    if (!find()) {
      const data = await api.get<{ messages: Message[] }>(`/api/chats/${chat.id}/messages${qs({ topic_id: topicId, around_id: id, limit: 60 })}`);
      useStore.setState((s) => ({ messages: { ...s.messages, [k]: data.messages }, hasMore: { ...s.hasMore, [k]: true } }));
      await new Promise((r) => requestAnimationFrame(r));
    }
    find()?.scrollIntoView({ block: "center" });
    setHighlight(id);
    window.setTimeout(() => setHighlight(0), 1500);
  }, [chat.id, topicId, k]);

  // загрузка при открытии; переход к сообщению из поиска или уведомления
  useEffect(() => {
    setReplyTo(null);
    setEditing(null);
    atBottom.current = true;
    const target = Number(params.get("msg") || 0);
    const load = target ? jumpTo(target) : useStore.getState().loadMessages(chat.id, topicId);
    Promise.resolve(load).then(() => {
      if (!target) requestAnimationFrame(scrollToBottom);
      useStore.getState().markRead(chat.id, topicId);
    }).catch((e) => toast(e.message));
    if (target) {
      params.delete("msg");
      setParams(params, { replace: true });
    }
    const again = () => useStore.getState().loadMessages(chat.id, topicId).catch(() => {});
    window.addEventListener("portal:reconnected", again);
    return () => window.removeEventListener("portal:reconnected", again);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chat.id, topicId]);

  // новые сообщения: прокрутка вниз, если были внизу; отметка «прочитано»
  const lastId = messages.at(-1)?.id;
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (prevHeight.current !== null) {
      el.scrollTop = el.scrollHeight - prevHeight.current; // подгрузили старые — сохраняем позицию
      prevHeight.current = null;
    } else if (atBottom.current) {
      scrollToBottom();
    }
  }, [messages, scrollToBottom]);
  // картинки догружаются и меняют высоту ленты — остаёмся внизу, если были внизу
  useEffect(() => {
    const el = inner.current;
    if (!el) return;
    const ro = new ResizeObserver(() => atBottom.current && scrollToBottom());
    ro.observe(el);
    return () => ro.disconnect();
  }, [scrollToBottom]);
  useEffect(() => {
    if (lastId && atBottom.current && document.visibilityState === "visible") useStore.getState().markRead(chat.id, topicId);
  }, [lastId, chat.id, topicId]);

  // «печатает» гаснет само
  useEffect(() => {
    if (!typing?.length) return;
    const t = window.setTimeout(() => tick((x) => x + 1), 5200);
    return () => window.clearTimeout(t);
  }, [typing]);

  async function onScroll() {
    const el = scroller.current!;
    atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    setShowJump(!atBottom.current);
    if (atBottom.current) useStore.getState().markRead(chat.id, topicId);
    if (el.scrollTop < 200 && hasMore && !loading && messages.length) {
      setLoading(true);
      prevHeight.current = el.scrollHeight;
      try {
        await useStore.getState().loadMessages(chat.id, topicId, messages[0].id);
      } finally {
        setLoading(false);
      }
    }
  }


  const canWrite = topic ? topic.can_write : chat.can_write !== false;
  const nowTyping = (typing || []).filter((t) => t.until > Date.now());
  const peer = chat.peer && "id" in chat.peer ? chat.peer : null;
  const subtitle = nowTyping.length
    ? `${nowTyping.map((t) => t.name.split(" ")[0]).join(", ")} печатает…`
    : chat.kind === "dm" && peer ? lastSeen(peer.last_seen_at, online[peer.id] ?? peer.online) + (peer.phone ? ` · ${peer.phone}` : "")
    : chat.kind === "group" ? `${chat.title} · ${plural(chat.members, ["участник", "участника", "участников"])}`
    : chat.kind === "assistant" ? "ИИ помощник" : "";
  const pushOn = topic ? topic.push : chat.push !== false;
  const isGroup = chat.kind === "group";

  const items = useMemo(() => messages.map((m, i) => {
    const prev = messages[i - 1];
    const next = messages[i + 1];
    const newDay = !prev || !sameDay(prev.created_at, m.created_at);
    // блок — подряд от одного человека без пауз дольше 5 минут
    const near = (a: Message, b: Message) => a.sender?.id === b.sender?.id && a.kind !== "service" && b.kind !== "service"
      && sameDay(a.created_at, b.created_at) && Math.abs(+new Date(b.created_at) - +new Date(a.created_at)) < 5 * 60_000;
    const sameNext = next && near(m, next);
    const samePrev = prev && !newDay && near(prev, m);
    return { m, newDay, tail: !sameNext, first: !samePrev };
  }), [messages]);
  // по дням: плашка даты прилипает к верху только в пределах своего дня и уступает место следующей
  const days = useMemo(() => {
    const out: { key: number; label: string; items: typeof items }[] = [];
    for (const it of items) {
      if (it.newDay || !out.length) out.push({ key: it.m.id, label: dayLabel(it.m.created_at), items: [] });
      out[out.length - 1].items.push(it);
    }
    return out;
  }, [items]);

  return (
    <>
      <div className="header">
        {!forum && <button className="icon-btn" onClick={() => nav(isGroup ? `/chat/${chat.id}` : "/")}><Back /></button>}
        {topic ? topicIcon(topic, 40, chat.level) : chatAvatar(chat, 40)}
        {chat.kind === "assistant" ? (
          <div className="title editable" title="Переименовать и сменить аватарку" onClick={() => setLook(true)}>
            <b className="name"><span className="t"><Emojify text={chat.title} /></span><Edit className="title-edit" /></b>
            <small className={nowTyping.length ? "active" : ""}>{subtitle}</small>
          </div>
        ) : (
          <div className="title">
            <b className="name"><span className="t"><Emojify text={topic ? topic.title : chat.title} /></span>
              {chat.kind === "dm" && peer && <UserTags department={peer.department} tags={peer.tags} small />}</b>
            <small className={nowTyping.length ? "active" : ""}>{subtitle}</small>
          </div>
        )}
        {chat.kind !== "service" && (
          <button className="icon-btn" title={pushOn ? "Выключить уведомления" : "Включить уведомления"} onClick={() => setPush(chat.id, topicId, !pushOn)}>
            {pushOn ? <Bell /> : <BellOff />}
          </button>
        )}
        {isGroup && <MembersButton chatId={chat.id} />}
      </div>
      <PinnedBar pins={pins} onJump={jumpTo} onUnpin={canPin ? (id) => togglePin(id, true) : undefined} />
      <div className="messages" ref={scroller} onScroll={onScroll}>
        <div className="messages-inner" ref={inner}>
          {loading && <Spinner />}
          {!messages.length && (
            <div className="service">
              {chat.kind === "assistant" ? "Напишите задачу — помощник ответит здесь." : topic?.inbox
                ? "Отправьте документы сюда: их увидят только получатели." : "Сообщений пока нет"}
            </div>
          )}
          {days.map((d) => (
            <section className="day-group" key={d.key}>
              <div className="day">{d.label}</div>
              {d.items.map(({ m, tail, first }) => (
                <MessageItem key={m.id} m={m} out={m.sender?.id === me.id} group={isGroup} first={first} tail={tail}
                  read={peerRead >= m.id} highlight={highlight === m.id}
                  onMenu={(mm, x, y) => setMenu({ m: mm, x, y })}
                  onOpenMedia={(a, all) => setLightbox({ items: all, index: all.indexOf(a) })}
                  onQuote={jumpTo} />
              ))}
            </section>
          ))}
        </div>
      </div>
      {showJump && <button className="jump" onClick={scrollToBottom}><Down /></button>}
      {canWrite ? (
        <Composer chatId={chat.id} topicId={topicId} replyTo={replyTo} editing={editing}
          onCancel={() => { setReplyTo(null); setEditing(null); }}
          onSent={() => { atBottom.current = true; requestAnimationFrame(scrollToBottom); }} />
      ) : (
        <div className="composer-wrap"><div className="readonly-note">
          {chat.kind === "service" ? "Служебные уведомления" : "В этом топике пишут только назначенные сотрудники"}
        </div></div>
      )}
      {menu && (
        <Menu x={menu.x} y={menu.y} onClose={() => setMenu(null)}>
          {menu.m.kind !== "deleted" && menu.m.kind !== "service" && (
            <div className="react-row">
              {reactions.map((r) => <button key={r} onClick={() => act(() => react(menu.m.id, r))}><Emoji e={r} size={26} /></button>)}
              <button className="more" title="Другие реакции" onClick={() => { setReactPick(menu.m); setMenu(null); }}><Plus width={20} /></button>
            </div>
          )}
          {canWrite && menu.m.kind !== "deleted" && <MenuItem icon={<Reply />} onClick={() => { setReplyTo(menu.m); setEditing(null); setMenu(null); }}>Ответить</MenuItem>}
          {chat.kind === "group" && menu.m.sender && !menu.m.sender.assistant && menu.m.sender.id !== me.id && menu.m.kind !== "deleted" && (
            <MenuItem icon={<Reply />} onClick={() => replyPrivately(menu.m)}>Ответить лично</MenuItem>
          )}
          {menu.m.text && <MenuItem icon={<Copy />} onClick={() => act(() => navigator.clipboard.writeText(menu.m.text), "Скопировано")}>Копировать текст</MenuItem>}
          {!["deleted", "service", "poll"].includes(menu.m.kind) && <MenuItem icon={<Forward />} onClick={() => { setForwarding(menu.m); setMenu(null); }}>Переслать</MenuItem>}
          {canPin && menu.m.kind !== "deleted" && menu.m.kind !== "service" && (() => {
            const pinned = pins.some((p) => p.id === menu.m.id);
            return <MenuItem icon={<Pin />} onClick={() => togglePin(menu.m.id, pinned)}>{pinned ? "Открепить" : "Закрепить"}</MenuItem>;
          })()}
          {menu.m.kind === "poll" && menu.m.sender?.id === me.id && !menu.m.poll?.closed && (
            <MenuItem icon={<Close />} onClick={() => act(async () => useStore.getState().upsertMessage(await api.post<Message>(`/api/messages/${menu.m.id}/close-poll`)), "Опрос завершён")}>Завершить опрос</MenuItem>
          )}
          {menu.m.sender?.id === me.id && ["text", "media"].includes(menu.m.kind) && (
            <MenuItem icon={<Edit />} onClick={() => { setEditing(menu.m); setReplyTo(null); setMenu(null); }}>Изменить</MenuItem>
          )}
          {menu.m.kind !== "deleted" && menu.m.kind !== "service" && (menu.m.sender?.id === me.id || (isGroup ? chat.can_manage : chat.kind === "assistant" && me.admin)) && (
            <MenuItem danger icon={<Trash />} onClick={async () => {
              const id = menu.m.id;
              setMenu(null);
              if (await ask("Удалить сообщение для всех?")) act(() => api.del(`/api/messages/${id}`));
            }}>Удалить</MenuItem>
          )}
        </Menu>
      )}
      {forwarding && <ForwardDialog msg={forwarding} onClose={() => setForwarding(null)} />}
      {look && (
        <GroupEditor group={{ id: chat.id, title: chat.title, icon: chat.icon }} endpoint={`/api/chats/${chat.id}/look`}
          heading="ИИ помощник" hint="Имя и аватарка видны только вам. Пусто — как задано в компании."
          onClose={() => setLook(false)}
          onDone={() => { setLook(false); useStore.getState().loadChats(); useStore.getState().loadChat(chat.id); }} />
      )}
      {reactPick && (
        <Modal title="Реакция" onClose={() => setReactPick(null)}>
          <div className="emoji-pop" style={{ marginTop: 0 }}>
            <EmojiPicker fit onSelect={(e) => { const id = reactPick.id; setReactPick(null); react(id, e).catch((err) => toast(err.message)); }} />
          </div>
        </Modal>
      )}
      {lightbox && <Lightbox items={lightbox.items} index={lightbox.index} onClose={() => setLightbox(null)} />}
    </>
  );
}

export default function ChatView() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const chatId = Number(id);
  const topicId = Number(params.get("topic") || 0) || null;
  const detail = useStore((s) => s.details[chatId]);
  const [error, setError] = useState("");
  const wide = useWide();

  useEffect(() => {
    setError("");
    useStore.getState().loadChat(chatId).catch((e) => setError(e.message));
  }, [chatId, topicId]);

  if (error) return <div className="empty-main"><span>{error}</span></div>;
  if (!detail) return <Spinner />;
  const calendar = detail.kind === "group" && !!params.get("calendar");
  const topic = topicId ? detail.topics.find((t) => t.id === topicId) || null : null;
  const body = calendar ? <Calendar chat={detail} forum={wide} />
    : detail.kind === "group" && !topic ? <div className="empty-main"><span>{topicId ? "Нет такого топика" : "Выберите топик"}</span></div>
    : <Conversation key={`${chatId}:${topicId}`} chat={detail} topic={topic} forum={wide && detail.kind === "group"} />;
  if (detail.kind !== "group") return body;
  // телефон: список топиков, топик — на весь экран; десктоп: топики колонкой рядом с открытым топиком
  if (!wide) return calendar || topicId ? body : <TopicList chat={detail} />;
  return (
    <div className="forum">
      <aside className="topics-pane"><TopicList chat={detail} pane active={calendar ? 0 : topicId} /></aside>
      <div className="forum-main">{body}</div>
    </div>
  );
}
