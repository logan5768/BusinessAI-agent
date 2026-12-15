// WebSocket с автоматическим переподключением. События уходят в хранилище.
import { useStore } from "./store";

let socket: WebSocket | null = null;
let retry = 0;
let stopped = true;
let pingTimer: number | undefined;

function url() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${location.host}/api/ws`;
}

function open() {
  if (stopped) return;
  socket = new WebSocket(url());
  socket.onopen = () => {
    retry = 0;
    // после переподключения подтягиваем пропущенное
    useStore.getState().loadChats().catch(() => {});
    window.dispatchEvent(new Event("portal:reconnected"));
    pingTimer = window.setInterval(() => send({ type: "ping" }), 25000);
  };
  socket.onmessage = (e) => {
    try {
      useStore.getState().handleEvent(JSON.parse(e.data));
    } catch {
      /* неизвестное событие */
    }
  };
  socket.onclose = (e) => {
    window.clearInterval(pingTimer);
    socket = null;
    if (e.code === 4401) return; // не вошли
    const delay = Math.min(30000, 1000 * 2 ** retry++);
    window.setTimeout(open, delay);
  };
}

export function connect() {
  if (!stopped) return;
  stopped = false;
  open();
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && !socket) {
      retry = 0;
      open();
    }
  });
}

export function send(data: unknown) {
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(data));
}

let lastTyping = 0;
export function sendTyping(chatId: number, topicId: number | null) {
  const now = Date.now();
  if (now - lastTyping < 3000) return;
  lastTyping = now;
  send({ type: "typing", chat_id: chatId, topic_id: topicId });
}
