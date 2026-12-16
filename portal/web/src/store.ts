import { create } from "zustand";

import { api, qs } from "./api";
import type { ChatDetail, ChatSummary, Company, Me, Message, Reminder } from "./types";

export const key = (chatId: number, topicId: number | null | undefined) => `${chatId}:${topicId || 0}`;

interface Typing {
  userId: number;
  name: string;
  until: number;
}

interface State {
  me: Me | null;
  meLoaded: boolean;
  company: Company | null;
  chats: ChatSummary[];
  details: Record<number, ChatDetail>;
  messages: Record<string, Message[]>;
  hasMore: Record<string, boolean>;
  peerRead: Record<string, number>;
  typing: Record<string, Typing[]>;
  online: Record<number, boolean>;
  reactions: string[];
  loginCode: { code: string; ip: string; user_agent: string } | null;
  reminders: Reminder[];   // пришедшие напоминания — карточкой поверх портала

  loadMe(): Promise<void>;
  loadChats(): Promise<void>;
  loadChat(id: number): Promise<ChatDetail>;
  loadMessages(chatId: number, topicId: number | null, before?: number): Promise<void>;
  upsertMessage(m: Message): void;
  markRead(chatId: number, topicId: number | null): void;
  handleEvent(ev: Record<string, unknown>): void;
}

function sortMessages(list: Message[]) {
  return list.sort((a, b) => a.id - b.id);
}

export const useStore = create<State>((set, get) => ({
  me: null,
  meLoaded: false,
  company: null,
  chats: [],
  details: {},
  messages: {},
  hasMore: {},
  peerRead: {},
  typing: {},
  online: {},
  reactions: [],
  loginCode: null,
  reminders: [],

  async loadMe() {
    const [company, me] = await Promise.all([
      api.get<Company>("/api/company"),
      api.get<Me>("/api/me").catch(() => null),
    ]);
    set({ company, me, meLoaded: true });
    if (company) document.title = company.name;
    if (me) {
      const st = await api.get<{ reactions: string[] }>("/api/reactions");
      set({ reactions: st.reactions });
    }
  },

  async loadChats() {
    const chats = await api.get<ChatSummary[]>("/api/chats");
    const online = { ...get().online };
    for (const c of chats) if (c.peer && "id" in c.peer) online[c.peer.id] = c.peer.online;
    set({ chats, online });
  },

  async loadChat(id) {
    const d = await api.get<ChatDetail>(`/api/chats/${id}`);
    set((s) => ({ details: { ...s.details, [id]: d } }));
    return d;
  },

  async loadMessages(chatId, topicId, before) {
    const k = key(chatId, topicId);
    const data = await api.get<{ messages: Message[]; last_read_id: number; peer_read_id: number }>(
      `/api/chats/${chatId}/messages${qs({ topic_id: topicId, before_id: before, limit: 50 })}`,
    );
    set((s) => {
      const old = before ? s.messages[k] || [] : (s.messages[k] || []).filter((m) => m.pending);
      const ids = new Set(data.messages.map((m) => m.id));
      return {
        messages: { ...s.messages, [k]: sortMessages([...old.filter((m) => !ids.has(m.id)), ...data.messages]) },
        hasMore: { ...s.hasMore, [k]: data.messages.length >= 50 },
        peerRead: { ...s.peerRead, [k]: Math.max(s.peerRead[k] || 0, data.peer_read_id) },
      };
    });
  },

  upsertMessage(m) {
    const k = key(m.chat_id, m.topic_id);
    set((s) => {
      const list = s.messages[k];
      if (!list) return {};
      const i = list.findIndex((x) => x.id === m.id);
      if (m.kind === "deleted") return { messages: { ...s.messages, [k]: list.filter((x) => x.id !== m.id) } };
      const next = i >= 0 ? list.map((x) => (x.id === m.id ? m : x)) : sortMessages([...list, m]);
      return { messages: { ...s.messages, [k]: next } };
    });
  },

  markRead(chatId, topicId) {
    const list = get().messages[key(chatId, topicId)];
    const last = list?.filter((m) => !m.pending).at(-1);
    if (!last) return;
    api.post(`/api/chats/${chatId}/read`, { topic_id: topicId, message_id: last.id }).catch(() => {});
    set((s) => ({
      chats: s.chats.map((c) => (c.id === chatId && c.kind !== "group" ? { ...c, unread: 0 } : c)),
      details: s.details[chatId]
        ? {
            ...s.details,
            [chatId]: {
              ...s.details[chatId],
              topics: s.details[chatId].topics.map((t) => (t.id === topicId ? { ...t, unread: 0 } : t)),
            },
          }
        : s.details,
    }));
  },

  handleEvent(ev) {
    const type = ev.type as string;
    if (type === "message" || type === "message_edited" || type === "message_updated" || type === "message_deleted") {
      const m = ev.message as Message;
      get().upsertMessage(m);
      if (type === "message") {
        set((s) => ({ typing: { ...s.typing, [key(m.chat_id, m.topic_id)]: [] } }));
        get().loadChats().catch(() => {});
      } else if (get().chats.some((c) => c.last_message?.id === m.id)) {
        // правка или удаление последнего сообщения — обновить подпись в списке чатов («Кот думает…» → ответ)
        get().loadChats().catch(() => {});
      }
    } else if (type === "read") {
      const k = key(ev.chat_id as number, ev.topic_id as number | null);
      set((s) => ({ peerRead: { ...s.peerRead, [k]: Math.max(s.peerRead[k] || 0, ev.message_id as number) } }));
    } else if (type === "typing") {
      const k = key(ev.chat_id as number, ev.topic_id as number | null);
      const u = ev.user as { id: number; name: string };
      set((s) => ({
        typing: {
          ...s.typing,
          [k]: [...(s.typing[k] || []).filter((t) => t.userId !== u.id), { userId: u.id, name: u.name, until: Date.now() + 5000 }],
        },
      }));
    } else if (type === "presence") {
      set((s) => ({ online: { ...s.online, [ev.user_id as number]: ev.online as boolean } }));
    } else if (type === "events") {
      window.dispatchEvent(new CustomEvent("portal:events", { detail: ev }));
      const id = ev.chat_id as number;
      if (get().details[id]) get().loadChat(id).catch(() => {});
    } else if (type === "tags_changed") {
      api.get<Company>("/api/company").then((company) => set({ company })).catch(() => {});
      get().loadChats().catch(() => {});
      for (const id of Object.keys(get().details)) get().loadChat(Number(id)).catch(() => {});
    } else if (type === "pins") {
      window.dispatchEvent(new CustomEvent("portal:pins", { detail: ev }));
    } else if (type === "chats_changed") {
      get().loadChats().catch(() => {});
      const id = ev.chat_id as number;
      if (get().details[id]) get().loadChat(id).catch(() => {});
    } else if (type === "reminder") {
      const r = ev.reminder as Reminder;
      set((s) => ({ reminders: [...s.reminders.filter((x) => x.id !== r.id), r] }));
    } else if (type === "login_code") {
      set({ loginCode: ev as unknown as State["loginCode"] });
    }
  },
}));
