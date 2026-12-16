import { useEffect, useRef, useState } from "react";

import { api } from "../api";
import { key, useStore } from "../store";
import type { Message } from "../types";
import { compressImage, preview } from "../util";
import { sendTyping } from "../ws";
import EmojiPicker from "./EmojiPicker";
import { Attach, Close, Edit, FileIcon, Image as ImageIcon, Mic, Plus, Poll, Reply, Send, Smile, Trash } from "./Icons";
import { Menu, MenuItem, Modal, toast } from "./ui";

function Picker({ onEmoji, onClose }: { onEmoji: (e: string) => void; onClose: () => void }) {
  const [tab, setTab] = useState<"emoji" | "stickers">("emoji");
  useEffect(() => {
    const close = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [onClose]);
  return (
    <div className="picker">
      <div className="tabs">
        <button className={tab === "emoji" ? "on" : ""} onClick={() => setTab("emoji")}>Эмодзи</button>
        <button className={tab === "stickers" ? "on" : ""} onClick={() => setTab("stickers")}>Стикеры</button>
        <button style={{ flex: "0 0 44px" }} onClick={onClose}><Close width={18} /></button>
      </div>
      {tab === "emoji" ? <EmojiPicker onSelect={onEmoji} fit /> : <div className="soon">Стикеры — скоро…</div>}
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

// Распознавание речи браузера (Chrome, Edge, Safari, Android). Типов в стандартной библиотеке TS нет.
interface SpeechRec {
  lang: string; continuous: boolean; interimResults: boolean;
  onresult: ((e: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void; stop(): void; abort(): void;
}
function speechApi(): (new () => SpeechRec) | null {
  const w = window as unknown as Record<string, unknown>;
  return (w.SpeechRecognition || w.webkitSpeechRecognition || null) as (new () => SpeechRec) | null;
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
  const [listening, setListening] = useState(false);
  const speech = useRef<SpeechRec | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const mediaInput = useRef<HTMLInputElement>(null);
  const [attach, setAttach] = useState<{ x: number; y: number } | null>(null);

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
  useEffect(() => () => speech.current?.abort(), [chatId, topicId]);   // ушли из чата — диктовку остановить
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

  async function sendPoll(p: { question: string; options: string[]; anonymous: boolean; multiple: boolean }) {
    setPoll(false);
    try {
      useStore.getState().upsertMessage(await api.post<Message>(`/api/chats/${chatId}/polls`, { ...p, topic_id: topicId }));
      onSent();
    } catch (e) {
      toast((e as Error).message);
    }
  }

  // Голосовой набор: речь сразу превращается в текст в поле ввода — его можно поправить и отправить.
  function dictate() {
    if (listening) { speech.current?.stop(); return; }
    const Rec = speechApi();
    if (!Rec) { toast("Голосовой набор не поддерживается этим браузером"); return; }
    const r = new Rec();
    r.lang = "ru-RU";
    r.continuous = true;
    r.interimResults = true;
    const el = area.current;
    const at = el?.selectionStart ?? text.length;
    const before = text.slice(0, at), after = text.slice(el?.selectionEnd ?? at);
    const sep = before && !/\s$/.test(before) ? " " : "";
    let final = "";
    r.onresult = (e) => {
      let interim = "";
      for (let k = e.resultIndex; k < e.results.length; k++) {
        const t = e.results[k][0].transcript;
        if (e.results[k].isFinal) final += t; else interim += t;
      }
      const said = (final + interim).replace(/\s+/g, " ").trimStart();
      const spoken = before ? said : said.charAt(0).toUpperCase() + said.slice(1);
      setText(before + (spoken ? sep + spoken : "") + after);
    };
    r.onerror = (e) => {
      if (e.error === "not-allowed" || e.error === "service-not-allowed") toast("Нет доступа к микрофону");
      else if (e.error !== "no-speech" && e.error !== "aborted") toast("Голосовой набор сейчас недоступен");
    };
    r.onend = () => { setListening(false); speech.current = null; requestAnimationFrame(() => area.current?.focus()); };
    speech.current = r;
    try { r.start(); setListening(true); } catch { toast("Голосовой набор сейчас недоступен"); }
  }

  const quoted = editing || replyTo;
  return (
    <div className="composer-wrap" style={{ position: "relative" }}>
      {picker && <Picker onClose={() => setPicker(false)} onEmoji={(e) => {
        const el = area.current;
        const s = el?.selectionStart ?? text.length;
        setText((t) => t.slice(0, s) + e + t.slice(el?.selectionEnd ?? s));
        requestAnimationFrame(() => {
          if (!window.matchMedia("(pointer: coarse)").matches) el?.focus();
          el?.setSelectionRange(s + e.length, s + e.length);
        });
      }} />}
      {attach && (
        <Menu x={attach.x} y={attach.y} onClose={() => setAttach(null)}>
          <MenuItem icon={<ImageIcon />} onClick={() => { setAttach(null); mediaInput.current?.click(); }}>Фото или видео</MenuItem>
          <MenuItem icon={<FileIcon />} onClick={() => { setAttach(null); fileInput.current?.click(); }}>Файл</MenuItem>
          <MenuItem icon={<Poll />} onClick={() => { setAttach(null); setPoll(true); }}>Опрос</MenuItem>
        </Menu>
      )}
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
        {(
          <>
            <div className="field">
              <button className="icon-btn" onClick={() => setPicker(!picker)} title="Эмодзи"><Smile /></button>
              <textarea ref={area} rows={1} placeholder={listening ? "Говорите…" : "Сообщение"} value={text}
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
              {text.trim() && !listening && speechApi() && (
                <button className="icon-btn" onClick={dictate} title="Продолжить голосом"><Mic width={22} /></button>
              )}
              {!editing && (
                <button className="icon-btn" title="Фото, файл или опрос" onClick={(e) => {
                  const r = e.currentTarget.getBoundingClientRect();
                  setAttach({ x: r.right - 220, y: r.top - 160 });
                }}><Attach /></button>
              )}
              {[mediaInput, fileInput].map((ref, i) => (
                <input key={i} ref={ref} type="file" multiple hidden accept={i === 0 ? "image/*,video/*" : undefined} onChange={(e) => {
                  sendFiles([...(e.target.files || [])].slice(0, 10));
                  e.target.value = "";
                }} />
              ))}
            </div>
            {listening ? (
              <button className="send-btn dictating" onClick={dictate} title="Остановить голосовой набор"><Mic /></button>
            ) : text.trim() || editing || !speechApi() ? (
              <button className="send-btn" onClick={sendText} disabled={busy || !text.trim()} title="Отправить"><Send /></button>
            ) : (
              <button className="send-btn" onClick={dictate} disabled={busy} title="Голосовой набор"><Mic /></button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
