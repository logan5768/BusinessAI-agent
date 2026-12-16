export interface Me {
  id: number;
  first_name: string;
  last_name: string;
  full_name: string;
  department: string | null;
  phone?: string | null;
  tags: string[];
  level: number;
  role: "owner" | "admin" | "member";
  admin: boolean;            // может редактировать портал (роль или тег с таким правом)
  device_id: number | null;
}

export interface Tag {
  name: string;
  color: number;
  special: boolean;          // второй уровень доступа
  level: number;
  admin: boolean;            // даёт право редактировать портал
}

export interface Company {
  name: string;
  departments: string[];
  special_tags: string[];
  assistants: Record<string, { name: string; emoji: string }>;
  links?: { name: string; url: string }[];
  tags?: Tag[];
  demo?: boolean;
  festive?: boolean;        // false — администратор выключил новогоднее оформление для всех
}

export interface UserBrief {
  id: number;
  name: string;
  department: string | null;
  tags: string[];
  assistant: boolean;
  assistant_level?: number | null;
  online: boolean;
  last_seen_at?: string | null;
  phone?: string | null;   // только тем, кому положено видеть (второй уровень, админы)
}

export type ChatKind = "group" | "dm" | "assistant" | "service";

export interface ChatSummary {
  id: number;
  kind: ChatKind;
  title: string;
  icon?: string | null;
  level: number;
  peer: (UserBrief & { assistant_level?: number }) | { assistant_level: number } | null;
  unread: number;
  last_message: { id: number; text: string; kind: string; created_at: string; sender: string | null } | null;
  pinned: boolean;
  removable?: boolean;   // группа, которую владелец может удалить
  last_message_at: string | null;
}

export interface Topic {
  id: number;
  title: string;
  icon: string | null;
  dept: number | null;
  pinned: boolean;
  last_message: { id: number; text: string; kind: string; created_at: string; sender: string | null } | null;
  unread: number;
  can_write: boolean;
  inbox: boolean;
  assistant: boolean;
  loud: boolean;
  system?: "alerts" | "assistant" | null;   // системный топик: всегда есть, не удаляется
  write_tags: string[];
  push: boolean;
}

export interface ChatDetail extends ChatSummary {
  can_write: boolean | null;
  can_manage?: boolean;
  push: boolean | null;
  topics: Topic[];
  members: number;
  next_event?: CalEvent | null;
  mine_events?: CalEvent[];      // события своего отдела ±сутки — отметка «сегодня»
}

export interface CalEvent {
  id: number;
  chat_id: number;
  title: string;
  starts_at: string;
  ends_at: string | null;
  all_day: boolean;
  place: string;
  notes: string;
  tags: string[];
  author: string | null;
  mine: boolean;
  can_edit: boolean;
}

export interface Attachment {
  id: number;
  kind: "photo" | "video" | "voice" | "file";
  filename: string;
  mime: string;
  size: number;
  width: number | null;
  height: number | null;
  duration: number | null;
  url: string;
  thumb_url: string | null;
}

export interface Poll {
  question: string;
  anonymous: boolean;
  multiple: boolean;
  closed: boolean;
  total_voters: number;
  options: { text: string; count: number; voters: string[] | null }[];
  my: number[];
}

export interface Button {
  text: string;
  data?: string;
  url?: string;
  line?: string;   // «Отменить» помощника: строка о сделанном, ссылка рисуется в её конце
}

export interface Message {
  id: number;
  chat_id: number;
  topic_id: number | null;
  kind: "text" | "media" | "sticker" | "poll" | "service" | "deleted";
  sender: UserBrief | null;
  text: string;
  reply_to_id: number | null;
  reply_to?: { id: number; sender: string; text: string; kind: string };
  forward: { from: string; chat: string } | null;
  buttons: Button[][] | null;
  extra: Record<string, unknown> | null;
  created_at: string;
  edited_at: string | null;
  attachments: Attachment[];
  reactions: { emoji: string; count: number; user_ids: number[] }[];
  poll?: Poll;
  pending?: boolean;
}

export interface Device {
  id: number;
  user_agent: string;
  ip: string;
  created_at: string;
  last_seen_at: string;
  current?: boolean;
}

export interface Reminder {
  id: number;
  text: string;
  due_at: string | null;   // null — «когда появится»
  sent: boolean;
  on_online?: boolean;
  author?: string | null;   // поставил коллега (по поручению) — «от кого»
}
