import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../api";
import { Back, Logout, Shield } from "../components/Icons";
import { Avatar, Toggle, ask, toast } from "../components/ui";
import Companies from "../components/Companies";
import { TagPicker, UserTags } from "../components/Tags";
import { useStore } from "../store";
import type { Device } from "../types";
import { deviceName, lastSeen } from "../util";

function b64ToBytes(b64: string): Uint8Array<ArrayBuffer> {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

export async function enablePush(): Promise<boolean> {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    toast("Этот браузер не поддерживает уведомления. На iPhone добавьте портал на экран «Домой».");
    return false;
  }
  if ((await Notification.requestPermission()) !== "granted") {
    toast("Уведомления запрещены в настройках браузера");
    return false;
  }
  const reg = await navigator.serviceWorker.ready;
  const { key } = await api.get<{ key: string }>("/api/push/key");
  const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) });
  await api.post("/api/push/subscribe", sub.toJSON());
  return true;
}

async function pushState(): Promise<boolean> {
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || Notification.permission !== "granted") return false;
  const reg = await navigator.serviceWorker.getRegistration();
  return !!(await reg?.pushManager.getSubscription());
}

export default function SettingsPage() {
  const nav = useNavigate();
  const me = useStore((s) => s.me)!;
  const company = useStore((s) => s.company);
  const [devices, setDevices] = useState<Device[]>([]);
  const [push, setPushOn] = useState(false);
  const [theme, setTheme] = useState(() => {
    try { return localStorage.getItem("theme") || "light"; } catch { return "light"; }
  });

  const loadDevices = () => api.get<Device[]>("/api/devices").then(setDevices).catch(() => {});
  useEffect(() => {
    loadDevices();
    pushState().then(setPushOn);
  }, []);

  async function togglePush(on: boolean) {
    try {
      if (on) setPushOn(await enablePush());
      else {
        const reg = await navigator.serviceWorker.getRegistration();
        await (await reg?.pushManager.getSubscription())?.unsubscribe();
        await api.del("/api/push/subscribe");
        setPushOn(false);
      }
    } catch (e) {
      toast((e as Error).message);
    }
  }

  const [festive, setFestive] = useState(() => {
    try { return localStorage.getItem("festive") === "newyear"; } catch { return false; }
  });
  function toggleFestive(on: boolean) {
    setFestive(on);
    try { if (on) localStorage.setItem("festive", "newyear"); else localStorage.removeItem("festive"); } catch { /* ignore */ }
    window.dispatchEvent(new Event("portal:theme"));
  }

  function chooseTheme(t: string) {
    setTheme(t);
    try { localStorage.setItem("theme", t); } catch { /* ignore */ }
    window.dispatchEvent(new Event("portal:theme"));
  }

  async function revoke(d: Device) {
    if (!await ask(d.current ? "Выйти на этом устройстве?" : `Завершить сеанс: ${deviceName(d.user_agent)}?`, "Выйти")) return;
    await api.del(`/api/devices/${d.id}`);
    if (d.current) window.location.replace("/");
    else loadDevices();
  }

  async function saveMe(body: { department?: string; phone?: string }) {
    try {
      const m = await api.patch<typeof me>("/api/me", body);
      useStore.setState({ me: { ...me, ...m } });
      toast("Сохранено");
    } catch (e) {
      toast((e as Error).message);
    }
  }

  return (
    <>
      <div className="header">
        <button className="icon-btn" onClick={() => nav("/")}><Back /></button>
        <div className="title"><b>Настройки</b></div>
      </div>
      <div className="page">
        <div className="page-inner">
          <div className="card-box">
            <div className="kv">
              <Avatar id={me.id} name={me.full_name} size={64} />
              <div className="body">
                <b style={{ fontSize: 18 }}>{me.full_name}</b>
                <UserTags department={me.department} tags={me.tags} />
                <small>{company?.name} · {me.level > 1 ? "второй уровень доступа" : "сотрудник"}{me.role === "owner" ? " · владелец" : me.role === "admin" ? " · администратор" : ""}</small>
              </div>
            </div>
          </div>

          <div className="card-box co-card">
            <Companies />
          </div>

          <div className="card-box">
            <h4>Мой тег</h4>
            <div className="kv">
              <div className="body">Тег<small>Один тег: отдел или должность. Топик отдела — с цветным шариком того же цвета</small></div>
              <TagPicker value={me.department} onPick={(name) => saveMe({ department: name })} />
            </div>
            <div className="kv">
              <div className="body">Рабочий телефон<small>Видят коллеги второго уровня доступа и администраторы</small></div>
              <input className="input" style={{ width: 170 }} inputMode="tel" placeholder="+7 900 123-45-67"
                     defaultValue={me.phone || ""} maxLength={24}
                     onBlur={(e) => { const v = e.target.value.trim(); if (v !== (me.phone || "")) saveMe({ phone: v }); }}
                     onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
            </div>
          </div>

          <div className="card-box">
            <h4>Уведомления</h4>
            <div className="kv">
              <div className="body">Push-уведомления на этом устройстве<small>Звук только из топика вашего отдела, оповещений, личных чатов и помощника. Остальное — настраивается колокольчиком в чате.</small></div>
              <Toggle on={push} onChange={togglePush} />
            </div>
          </div>

          <div className="card-box">
            <h4>Оформление</h4>
            <div className="kv">
              <div className="body">Тема</div>
              <div className="chips">
                {[["light", "Светлая"], ["dark", "Тёмная"], ["auto", "Как в системе"]].map(([v, l]) => (
                  <button key={v} className={`chip ${theme === v ? "on" : ""}`} onClick={() => chooseTheme(v)}>{l}</button>
                ))}
              </div>
            </div>
            {company?.festive !== false && <div className="kv">
              <div className="body">Новогоднее оформление<small>Снежинки и снег в чатах, гирлянда под шапками</small></div>
              <Toggle on={festive} onChange={toggleFestive} />
            </div>}
          </div>

          <div className="card-box">
            <h4>Устройства</h4>
            {devices.map((d) => (
              <div className="kv" key={d.id}>
                <div className="body">
                  {deviceName(d.user_agent)}{d.current && <span className="muted"> · это устройство</span>}
                  <small>IP {d.ip || "—"} · {lastSeen(d.last_seen_at, false).replace("был(а) ", "")}</small>
                </div>
                <button className="btn flat" onClick={() => revoke(d)}>{d.current ? "Выйти" : "Завершить"}</button>
              </div>
            ))}
            <div className="kv"><div className="body"><small>Чтобы войти на новом устройстве: откройте портал, нажмите «Я уже вхожу на другом устройстве» и введите код, который придёт сюда.</small></div></div>
          </div>

          <div className="card-box">
            {me.admin && (
              <div className="kv" style={{ cursor: "pointer" }} onClick={() => nav("/admin")}>
                <Shield width={20} className="muted" /><div className="body">Администрирование</div>
              </div>
            )}
            <div className="kv" style={{ cursor: "pointer", color: "var(--danger)" }} onClick={async () => {
              if (await ask("Выйти из портала на этом устройстве?", "Выйти"))
                api.post("/api/auth/logout").finally(() => window.location.replace("/"));
            }}>
              <Logout width={20} /><div className="body">Выйти</div>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
