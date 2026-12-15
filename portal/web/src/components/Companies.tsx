import { useState } from "react";

import { useStore } from "../store";
import { Close, Plus } from "./Icons";
import { Avatar, Menu, Modal, toast } from "./ui";

// Компании (порталы): этот портал, порталы из настроек сервера (PORTAL_LINKS) и добавленные вручную.
// У каждой компании свой портал и свои данные; переключение — переход на адрес её портала.
// Список есть в шапке чатов (кнопка компании), в настройках и на экране входа.

interface Link { name: string; url: string }
const KEY = "portals";

function saved(): Link[] {
  try {
    return JSON.parse(localStorage.getItem(KEY) || "[]");
  } catch {
    return [];
  }
}

// localhost и 127.0.0.1 — один и тот же компьютер
const norm = (u: string) => u.replace("//localhost", "//127.0.0.1").replace(/\/$/, "");

export function useCompanies() {
  const company = useStore((s) => s.company);
  const [own, setOwn] = useState<Link[]>(saved);
  const here = norm(location.origin);
  const others = [...(company?.links || []), ...own]
    .filter((l, i, a) => norm(l.url) !== here && a.findIndex((x) => norm(x.url) === norm(l.url)) === i);
  function store(list: Link[]) {
    setOwn(list);
    try { localStorage.setItem(KEY, JSON.stringify(list)); } catch { /* ignore */ }
  }
  return { name: company?.name || "Портал", others, own, store };
}

function AddCompany({ c, onClose }: { c: ReturnType<typeof useCompanies>; onClose: () => void }) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  function add() {
    let u = url.trim();
    if (!/^https?:\/\//.test(u)) u = `https://${u}`;
    try {
      u = new URL(u).origin;
    } catch {
      toast("Проверьте адрес портала");
      return;
    }
    c.store([...c.own.filter((l) => l.url !== u), { name: name.trim() || new URL(u).host, url: u }]);
    onClose();
  }
  return (
    <Modal title="Добавить компанию" onClose={onClose} actions={<>
      <button className="btn flat" onClick={onClose}>Отмена</button>
      <button className="btn" disabled={!url.trim()} onClick={add}>Добавить</button>
    </>}>
      <label className="field-label">Название</label>
      <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Например, основная компания" autoFocus />
      <label className="field-label">Адрес портала</label>
      <input className="input" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="portal.example.com" />
      <p className="hint">Адрес дают в компании. Вход в каждую компанию — по её QR-коду; в этой вы останетесь.</p>
    </Modal>
  );
}

/** Список компаний: текущая, остальные (переход), «Добавить компанию». */
export default function Companies({ title = true }: { title?: boolean }) {
  const c = useCompanies();
  const [adding, setAdding] = useState(false);
  return (
    <div className="companies">
      {title && <div className="section">Компании</div>}
      <div className="co-row current">
        <Avatar id="here" name={c.name} size={36} />
        <span>{c.name}</span><small>вы здесь</small>
      </div>
      {c.others.map((l) => (
        <div key={l.url} className="co-row" onClick={() => location.assign(l.url)}>
          <Avatar id={l.url} name={l.name} size={36} />
          <span>{l.name}</span><small>{new URL(l.url).host}</small>
          {c.own.some((x) => x.url === l.url) && (
            <button className="icon-btn" title="Убрать из списка" onClick={(e) => { e.stopPropagation(); c.store(c.own.filter((x) => x.url !== l.url)); }}>
              <Close width={16} />
            </button>
          )}
        </div>
      ))}
      <button className="co-row add" onClick={() => setAdding(true)}>
        <span className="co-plus"><Plus width={20} /></span><span>Добавить компанию</span>
      </button>
      {adding && <AddCompany c={c} onClose={() => setAdding(false)} />}
    </div>
  );
}

/** Кнопка компании в шапке списка чатов: нажали — список компаний для переключения. */
export function CompanySwitcher() {
  const c = useCompanies();
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  return (
    <>
      <button className="company-btn" title={`${c.name} — компании`} onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        setAt({ x: r.left, y: r.bottom + 6 });
      }}>
        <Avatar id="here" name={c.name} size={34} />
        {c.others.length > 0 && <i className="co-count">{c.others.length + 1}</i>}
      </button>
      {at && (
        <Menu x={at.x} y={at.y} onClose={() => setAt(null)}>
          <div className="co-menu"><Companies /></div>
        </Menu>
      )}
    </>
  );
}
