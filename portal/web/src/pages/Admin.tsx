import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../api";
import { Back, Copy, QrIcon, Trash } from "../components/Icons";
import { Avatar, Modal, Toggle, toast } from "../components/ui";
import { useStore } from "../store";
import { deviceName, lastSeen, listTime } from "../util";

interface AdminUser {
  id: number;
  full_name: string;
  department: string | null;
  tags: string[];
  level: number;
  role: "owner" | "admin" | "member";
  blocked: boolean;
  created_at: string;
  last_seen_at: string | null;
  devices: { id: number; user_agent: string; ip: string; created_at: string; last_seen_at: string }[];
}

interface Invite {
  id: number;
  kind: string;
  level: number;
  user_id: number | null;
  note: string;
  url: string;
  created_at: string;
  expires_at: string | null;
  max_uses: number | null;
  uses: number;
  revoked: boolean;
  usable: boolean;
}

interface AuthEvent {
  id: number;
  event: string;
  full_name: string;
  department: string;
  ip: string;
  user_agent: string;
  created_at: string;
}

const EVENT_NAMES: Record<string, string> = {
  register: "Регистрация", link_device: "Новое устройство (код)", personal_qr: "Вход по личному QR", owner: "Владелец",
  logout: "Выход", level_up: "Второй уровень по QR", admin_change: "Изменение админом",
};

function QrModal({ inv, onClose }: { inv: Invite; onClose: () => void }) {
  return (
    <Modal title={inv.kind === "personal" ? "Личный QR" : inv.level > 1 ? "QR второго уровня" : "QR для сотрудников"} onClose={onClose}
           actions={<button className="btn" onClick={onClose}>Готово</button>}>
      <div className="center">
        <img className="qr-img" src={`/api/admin/invites/${inv.id}/qr.png`} alt="QR" style={{ width: 240, height: 240 }} />
        <p className="hint" style={{ wordBreak: "break-all" }}>{inv.url}</p>
        <button className="btn flat" onClick={() => navigator.clipboard.writeText(inv.url).then(() => toast("Ссылка скопирована"))}><Copy width={16} /> Копировать ссылку</button>
        <p className="hint">Покажите QR сотруднику или распечатайте. {inv.expires_at ? `Действует до ${new Date(inv.expires_at).toLocaleString("ru-RU")}.` : "Без срока."}</p>
      </div>
    </Modal>
  );
}

function Users({ specialTags, departments }: { specialTags: string[]; departments: string[] }) {
  const me = useStore((s) => s.me)!;
  const owner = me.role === "owner";
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [open, setOpen] = useState<number | null>(null);
  const [qr, setQr] = useState<Invite | null>(null);
  const [q, setQ] = useState("");
  const load = () => api.get<AdminUser[]>("/api/admin/users").then(setUsers).catch((e) => toast(e.message));
  useEffect(() => { load(); }, []);

  async function patch(u: AdminUser, body: Record<string, unknown>) {
    try {
      await api.patch(`/api/admin/users/${u.id}`, body);
      await load();
    } catch (e) {
      toast((e as Error).message);
    }
  }
  async function personalQr(u: AdminUser) {
    try {
      setQr(await api.post<Invite>("/api/admin/invites", { kind: "personal", user_id: u.id, hours: 24 }));
    } catch (e) {
      toast((e as Error).message);
    }
  }

  const shown = users.filter((u) => `${u.full_name} ${u.department || ""} ${u.tags.join(" ")}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="page-inner">
      <input className="input" placeholder="Поиск сотрудника" value={q} onChange={(e) => setQ(e.target.value)} style={{ marginBottom: 10 }} />
      <div className="card-box">
        {shown.map((u) => (
          <div key={u.id}>
            <div className="row" style={{ margin: 0, borderRadius: 0, opacity: u.blocked ? 0.5 : 1 }} onClick={() => setOpen(open === u.id ? null : u.id)}>
              <Avatar id={u.id} name={u.full_name} size={42} />
              <div className="body">
                <div className="line">
                  <span className="name">{u.full_name}</span>
                  <span className="meta">{u.role === "owner" ? "владелец" : u.role === "admin" ? "админ" : ""}{u.level > 1 ? " · ур. 2" : ""}</span>
                </div>
                <div className="sub">{[u.department, ...u.tags].filter(Boolean).join(" · ")}{u.blocked ? " · заблокирован" : ""} · {lastSeen(u.last_seen_at, false)}</div>
              </div>
            </div>
            {open === u.id && (
              <div style={{ padding: "4px 16px 14px", borderBottom: "1px solid var(--border)" }}>
                <label className="field-label">Отдел</label>
                <select className="input" value={u.department || ""} onChange={(e) => patch(u, { department: e.target.value })}>
                  {!u.department && <option value="">—</option>}
                  {departments.map((d) => <option key={d}>{d}</option>)}
                </select>
                {owner && u.role !== "owner" && (
                  <>
                    <label className="field-label">Особые теги (дают второй уровень)</label>
                    <div className="chips">
                      {specialTags.map((t) => (
                        <button key={t} className={`chip ${u.tags.includes(t) ? "on" : ""}`}
                          onClick={() => patch(u, { tags: u.tags.includes(t) ? u.tags.filter((x) => x !== t) : [...u.tags, t] })}>{t}</button>
                      ))}
                    </div>
                    <div className="kv" style={{ padding: "10px 0" }}>
                      <div className="body">Второй уровень доступа</div>
                      <Toggle on={u.level > 1} onChange={(v) => patch(u, { level: v ? 2 : 1 })} />
                    </div>
                    <div className="kv" style={{ padding: "10px 0" }}>
                      <div className="body">Администратор<small>выпускает QR, видит журнал, управляет сотрудниками</small></div>
                      <Toggle on={u.role === "admin"} onChange={(v) => patch(u, { role: v ? "admin" : "member" })} />
                    </div>
                  </>
                )}
                <label className="field-label">Устройства</label>
                {u.devices.length ? u.devices.map((d) => (
                  <div key={d.id} className="hint">{deviceName(d.user_agent)} · IP {d.ip} · вход {listTime(d.created_at)} · {lastSeen(d.last_seen_at, false)}</div>
                )) : <div className="hint">Нет активных устройств</div>}
                <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
                  {!u.blocked && <button className="btn flat" onClick={() => personalQr(u)}><QrIcon width={16} /> Личный QR для входа</button>}
                  {u.role !== "owner" && (
                    <button className={`btn ${u.blocked ? "" : "danger"}`} onClick={() => {
                      if (u.blocked || window.confirm(`Заблокировать ${u.full_name}? Все его устройства выйдут из портала.`)) patch(u, { blocked: !u.blocked });
                    }}>{u.blocked ? "Разблокировать" : "Заблокировать"}</button>
                  )}
                </div>
              </div>
            )}
          </div>
        ))}
      </div>
      {qr && <QrModal inv={qr} onClose={() => setQr(null)} />}
    </div>
  );
}

function Invites() {
  const me = useStore((s) => s.me)!;
  const [list, setList] = useState<Invite[]>([]);
  const [level, setLevel] = useState(1);
  const [hours, setHours] = useState("168");
  const [maxUses, setMaxUses] = useState("");
  const [note, setNote] = useState("");
  const [qr, setQr] = useState<Invite | null>(null);
  const load = () => api.get<Invite[]>("/api/admin/invites").then(setList).catch((e) => toast(e.message));
  useEffect(() => { load(); }, []);

  async function create() {
    try {
      const inv = await api.post<Invite>("/api/admin/invites", {
        kind: "group", level, hours: hours ? Number(hours) : null, max_uses: maxUses ? Number(maxUses) : null, note,
      });
      setQr(inv);
      setNote("");
      load();
    } catch (e) {
      toast((e as Error).message);
    }
  }

  return (
    <div className="page-inner">
      <div className="card-box" style={{ padding: "4px 16px 16px" }}>
        <h4 style={{ padding: "8px 0 0" }}>Новый QR-код</h4>
        <label className="field-label">Для кого</label>
        <div className="chips">
          <button className={`chip ${level === 1 ? "on" : ""}`} onClick={() => setLevel(1)}>Сотрудники</button>
          {me.role === "owner" && <button className={`chip ${level === 2 ? "on" : ""}`} onClick={() => setLevel(2)}>Второй уровень доступа</button>}
        </div>
        <label className="field-label">Срок действия</label>
        <select className="input" value={hours} onChange={(e) => setHours(e.target.value)}>
          <option value="24">Сутки</option><option value="168">Неделя</option><option value="720">Месяц</option><option value="">Без срока</option>
        </select>
        <label className="field-label">Сколько раз можно использовать (пусто — без ограничения)</label>
        <input className="input" type="number" min={1} value={maxUses} onChange={(e) => setMaxUses(e.target.value)} />
        <label className="field-label">Заметка</label>
        <input className="input" value={note} maxLength={120} placeholder="например: склад, смена 2" onChange={(e) => setNote(e.target.value)} />
        <button className="btn block" style={{ marginTop: 14 }} onClick={create}>Создать QR</button>
      </div>
      <div className="card-box">
        <h4>Выпущенные</h4>
        {list.map((i) => (
          <div className="kv" key={i.id} style={{ opacity: i.usable ? 1 : 0.5 }}>
            <div className="body" style={{ cursor: "pointer" }} onClick={() => setQr(i)}>
              {i.kind === "personal" ? "Личный" : i.level > 1 ? "Второй уровень" : "Сотрудники"}{i.note ? ` · ${i.note}` : ""}
              <small>
                использован {i.uses}{i.max_uses ? ` из ${i.max_uses}` : ""} · {i.revoked ? "отозван" : i.expires_at ? `до ${new Date(i.expires_at).toLocaleDateString("ru-RU")}` : "без срока"}
                {!i.usable && !i.revoked ? " · недействителен" : ""}
              </small>
            </div>
            <button className="icon-btn" onClick={() => setQr(i)}><QrIcon /></button>
            {!i.revoked && <button className="icon-btn" onClick={async () => {
              if (!window.confirm("Отозвать QR? По нему больше нельзя будет войти.")) return;
              await api.del(`/api/admin/invites/${i.id}`);
              load();
            }}><Trash /></button>}
          </div>
        ))}
        {!list.length && <div className="kv"><div className="body"><small>Пока нет QR-кодов</small></div></div>}
      </div>
      {qr && <QrModal inv={qr} onClose={() => setQr(null)} />}
    </div>
  );
}

function Events() {
  const [list, setList] = useState<AuthEvent[]>([]);
  useEffect(() => { api.get<AuthEvent[]>("/api/admin/events").then(setList).catch((e) => toast(e.message)); }, []);
  return (
    <div className="page-inner">
      <div className="card-box">
        {list.map((e) => (
          <div className="kv" key={e.id}>
            <div className="body">
              {EVENT_NAMES[e.event] || e.event}: {e.full_name || "—"}{e.department ? ` · ${e.department}` : ""}
              <small>{new Date(e.created_at).toLocaleString("ru-RU")} · IP {e.ip || "—"} · {deviceName(e.user_agent)}</small>
            </div>
          </div>
        ))}
        {!list.length && <div className="kv"><div className="body"><small>Журнал пуст</small></div></div>}
      </div>
    </div>
  );
}

export default function Admin() {
  const nav = useNavigate();
  const me = useStore((s) => s.me)!;
  const company = useStore((s) => s.company);
  const [tab, setTab] = useState<"users" | "invites" | "events">("users");
  if (me.role === "member") return <div className="empty-main"><span>Только для администраторов</span></div>;
  return (
    <>
      <div className="header">
        <button className="icon-btn" onClick={() => nav("/")}><Back /></button>
        <div className="title"><b>Администрирование</b><small>{company?.name}</small></div>
      </div>
      <div className="tabs-bar">
        <button className={tab === "users" ? "on" : ""} onClick={() => setTab("users")}>Сотрудники</button>
        <button className={tab === "invites" ? "on" : ""} onClick={() => setTab("invites")}>QR-коды</button>
        <button className={tab === "events" ? "on" : ""} onClick={() => setTab("events")}>Журнал входов</button>
      </div>
      <div className="page">
        {tab === "users" && <Users specialTags={company?.special_tags || []} departments={company?.departments || []} />}
        {tab === "invites" && <Invites />}
        {tab === "events" && <Events />}
      </div>
    </>
  );
}
