import { useEffect, useRef, useState } from "react";

import { api } from "../api";
import { key, useStore } from "../store";
import type { Message } from "../types";
import { compressImage, duration, preview } from "../util";
import { sendTyping } from "../ws";
import { Attach, Close, Edit, Mic, Plus, Poll, Reply, Send, Smile, Trash } from "./Icons";
import { Modal, toast } from "./ui";

const EMOJI: [string, string][] = [
  ["Часто", "😀 😂 🙂 😉 😊 😍 🤔 😎 😅 🙏 👍 👎 👌 👏 🔥 ❤️ ✅ ❌ 🎉 💪"],
  ["Лица", "😁 😆 🤣 😇 🥰 😘 😋 😜 🤗 🤩 🥳 😏 😐 😑 🙄 😬 😴 😷 🤒 🤯 😳 🥺 😢 😭 😤 😡 🤬 😱 😨 😰"],
  ["Жесты", "👋 🤝 ✌️ 🤞 👊 ✊ 🙌 👐 🤲 ☝️ 👇 👉 👈 💅 🖐️ ✍️ 🫶"],
  ["Работа", "💼 📌 📎 📝 📅 📊 📈 📉 📦 🚚 🏭 🔧 🔨 ⚙️ 💡 🖥️ 📱 ☎️ 📧 💰 🧾 ⏰ ⏳ 🗂️ 📁"],
  ["Разное", "☕ 🍕 🍰 🎂 🎁 🎄 🌟 ⭐ ☀️ 🌧️ ❄️ 🌈 🐱 🐶 🚗 ✈️ 🏠 ⚽ 🎵 💬 ❓ ❗ 💯 🆗"],
];

function Picker({ onEmoji, onSticker, onClose }: { onEmoji: (e: string) => void; onSticker: (id: string) => void; onClose: () => void }) {
  const stickers = useStore((s) => s.stickers);
  const [tab, setTab] = useState<"emoji" | "stickers">("emoji");
  useEffect(() => {
    const close = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [onClose]);
  return (
    <div className="picker" onMouseDown={(e) => e.preventDefault()}>
      <div className="tabs">
        <button className={tab === "emoji" ? "on" : ""} onClick={() => setTab("emoji")}>Эмодзи</button>
        <button className={tab === "stickers" ? "on" : ""} onClick={() => setTab("stickers")}>Стикеры</button>
        <button style={{ flex: "0 0 44px" }} onClick={onClose}><Close width={18} /></button>
      </div>
      {tab === "emoji" ? (
        <div className="grid">
          {EMOJI.map(([cat, list]) => [
            <div className="cat" key={cat}>{cat}</div>,
            ...list.split(" ").map((e) => <button key={cat + e} onClick={() => onEmoji(e)}>{e}</button>),
          ])}
        </div>
      ) : (
        <div className="grid stickers">
          {stickers.map((s) => (
            <button key={s.id} title={s.title} onClick={() => onSticker(s.id)}><img src={`/stickers/${s.id}.svg`} alt={s.title} /></button>
          ))}
        </div>
      )}
    </div>
  );
}

function PollDialog({ onSend, onClose }: { onSend: (p: { question: string; options: string[]; anonymous: boolean; multiple: boolean }) => void; onClose: () => void }) {
  const [question, setQuestion] = useState("");
  const [options, setOptions] = useState(["", ""]);
  const [anonymous, setAnonymous] = useState(false);
  const [multiple, setMultiple] = useState(false);
  const ok = question.trim() && options.filter((o) => o.trim()).length >= 2;
  return (
    <Modal title="Новый опрос" onClose={onClose} actions={<>
      <button className="btn flat" onClick={onClose}>Отмена</button>
      <button className="btn" disabled={!ok} onClick={() => onSend({ question, options: options.filter((o) => o.trim()), anonymous, multiple })}>Создать</button>
    </>}>
      <label className="field-label">Вопрос</label>
      <input className="input" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={300} autoFocus />
      <label className="field-label">Варианты</label>
      {options.map((o, i) => (
        <div key={i} style={{ display: "flex", gap: 6, marginBottom: 6 }}>
          <input className="input" value={o} maxLength={100} placeholder={`Вариант ${i + 1}`}
                 onChange={(e) => setOptions(options.map((x, j) => (j === i ? e.target.value : x)))} />
          {options.length > 2 && <button className="icon-btn" onClick={() => setOptions(options.filter((_, j) => j !== i))}><Trash width={18} /></button>}
        </div>
      ))}
      {options.length < 12 && <button className="btn flat" onClick={() => setOptions([...options, ""])}><Plus width={16} /> Добавить вариант</button>}
      <label style={{ display: "flex", gap: 8, marginTop: 10 }}><input type="checkbox" checked={anonymous} onChange={(e) => setAnonymous(e.target.checked)} /> Анонимный</label>
      <label style={{ display: "flex", gap: 8, marginTop: 6 }}><input type="checkbox" checked={multiple} onChange={(e) => setMultiple(e.target.checked)} /> Несколько ответов</label>
    </Modal>
  );
}

interface Props {
  chatId: number;
  topicId: number | null;
  replyTo: Message | null;
  editing: Message | null;
  onCancel: () => void;
  onSent: () => void;
}

export default function Composer({ chatId, topicId, replyTo, editing, onCancel, onSent }: Props) {
  const draftKey = `draft:${key(chatId, topicId)}`;
  const [text, setText] = useState(() => sessionStorage.getItem(draftKey) || "");
  const [picker, setPicker] = useState(false);
  const [poll, setPoll] = useState(false);
  const [busy, setBusy] = useState(false);
  const [rec, setRec] = useState<{ start: number; recorder: MediaRecorder; chunks: Blob[] } | null>(null);
  const [recTime, setRecTime] = useState(0);
  const area = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const cancelRec = useRef(false);

  useEffect(() => {
    if (editing) setText(editing.text);
  }, [editing]);
  useEffect(() => {
    try {
      if (!editing) sessionStorage.setItem(draftKey, text);
    } catch { /* ignore */ }
  }, [text, draftKey, editing]);
  useEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [text]);
  useEffect(() => {
    if (!rec) return;
    const t = window.setInterval(() => setRecTime((Date.now() - rec.start) / 1000), 250);
    return () => window.clearInterval(t);
  }, [rec]);
  useEffect(() => {
    if (replyTo || editing) area.current?.focus();
  }, [replyTo, editing]);

  function done() {
    setText("");
    onCancel();
    onSent();
  }

  async function sendText() {
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    try {
      if (editing) {
        useStore.getState().upsertMessage(await api.patch<Message>(`/api/messages/${editing.id}`, { text: value }));
      } else {
        useStore.getState().upsertMessage(await api.post<Message>(`/api/chats/${chatId}/messages`, {
          topic_id: topicId, text: value, reply_to_id: replyTo?.id ?? null,
        }));
      }
      done();
    } catch (e) {
      toast((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function sendFiles(files: File[], extra: Record<string, string> = {}) {
    if (!files.length) return;
    setBusy(true);
    try {
      const form = new FormData();
      for (const f of files) form.append("files", await compressImage(f));
      if (topicId) form.append("topic_id", String(topicId));
      if (replyTo) form.append("reply_to_id", String(replyTo.id));
      if (!extra.voice) form.append("text", text.trim());
      for (const [k, v] of Object.entries(extra)) form.append(k, v);
      useStore.getState().upsertMessage(await api.post<Message>(`/api/chats/${chatId}/media`, form));
      if (!extra.voice) setText("");
      onCancel();
      onSent();
    } catch (e) {
      toast((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function sendSticker(id: string) {
    setPicker(false);
    try {
      useStore.getState().upsertMessage(await api.post<Message>(`/api/chats/${chatId}/stickers`, {
        sticker: id, topic_id: topicId, reply_to_id: replyTo?.id ?? null,
      }));
      onCancel();
      onSent();
    } catch (e) {
      toast((e as Error).message);
    }
  }

  async function sendPoll(p: { question: string; options: string[]; anonymous: boolean; multiple: boolean }) {
    setPoll(false);
    try {
      useStore.getState().upsertMessage(await api.post<Message>(`/api/chats/${chatId}/polls`, { ...p, topic_id: topicId }));
      onSent();
    } catch (e) {
      toast((e as Error).message);
    }
  }

  async function startRec() {
    if (!navigator.mediaDevices?.getUserMedia) {
      toast("Запись голоса недоступна: нужен HTTPS");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm"].find((t) => MediaRecorder.isTypeSupported(t));
      const recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
      const chunks: Blob[] = [];
      const start = Date.now();
      cancelRec.current = false;
      recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
      recorder.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        const secs = (Date.now() - start) / 1000;
        setRec(null);
        setRecTime(0);
        if (cancelRec.current || secs < 0.7) return;
        const mime = recorder.mimeType || "audio/webm";
        const ext = mime.includes("mp4") ? "m4a" : "webm";
        const file = new File(chunks, `voice.${ext}`, { type: mime.split(";")[0] });
        sendFiles([file], { voice: "true", duration: secs.toFixed(1) });
      };
      recorder.start(250);
      setRec({ start, recorder, chunks });
    } catch {
      toast("Нет доступа к микрофону");
    }
  }

  function stopRec(cancel: boolean) {
    cancelRec.current = cancel;
    rec?.recorder.stop();
  }

  const quoted = editing || replyTo;
  return (
    <div className="composer-wrap" style={{ position: "relative" }}>
      {picker && <Picker onClose={() => setPicker(false)} onSticker={sendSticker} onEmoji={(e) => {
        const el = area.current;
        const s = el?.selectionStart ?? text.length;
        setText(text.slice(0, s) + e + text.slice(el?.selectionEnd ?? s));
        requestAnimationFrame(() => el?.setSelectionRange(s + e.length, s + e.length));
      }} />}
      {poll && <PollDialog onSend={sendPoll} onClose={() => setPoll(false)} />}
      {quoted && (
        <div className="composer-extra">
          {editing ? <Edit width={20} color="var(--accent)" /> : <Reply width={20} color="var(--accent)" />}
          <div className="pb">
            <b>{editing ? "Редактирование" : `Ответ: ${quoted.sender?.name || ""}`}</b>
            <span>{preview(quoted.kind, quoted.text)}</span>
          </div>
          <button className="icon-btn" onClick={() => { onCancel(); if (editing) setText(""); }}><Close width={20} /></button>
        </div>
      )}
      <div className="composer">
        {rec ? (
          <>
            <button className="icon-btn" onClick={() => stopRec(true)} title="Отменить"><Trash /></button>
            <div className="recording"><i className="reddot" /><span>Запись… {duration(recTime)}</span></div>
            <button className="send-btn rec" onClick={() => stopRec(false)} title="Отправить"><Send /></button>
          </>
        ) : (
          <>
            <div className="field">
              <button className="icon-btn" onClick={() => setPicker(!picker)} title="Эмодзи и стикеры"><Smile /></button>
              <textarea ref={area} rows={1} placeholder="Сообщение" value={text}
                onChange={(e) => { setText(e.target.value); sendTyping(chatId, topicId); }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey && !("ontouchstart" in window)) {
                    e.preventDefault();
                    sendText();
                  }
                  if (e.key === "Escape" && quoted) onCancel();
                }}
                onPaste={(e) => {
                  const files = [...e.clipboardData.files];
                  if (files.length) {
                    e.preventDefault();
                    sendFiles(files);
                  }
                }} />
              {!editing && (
                <>
                  <button className="icon-btn" onClick={() => setPoll(true)} title="Опрос"><Poll /></button>
                  <button className="icon-btn" onClick={() => fileInput.current?.click()} title="Файл или фото"><Attach /></button>
                </>
              )}
              <input ref={fileInput} type="file" multiple hidden onChange={(e) => {
                sendFiles([...(e.target.files || [])].slice(0, 10));
                e.target.value = "";
              }} />
            </div>
            {text.trim() || editing ? (
              <button className="send-btn" onClick={sendText} disabled={busy} title="Отправить"><Send /></button>
            ) : (
              <button className="send-btn" onClick={startRec} disabled={busy} title="Голосовое сообщение"><Mic /></button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
