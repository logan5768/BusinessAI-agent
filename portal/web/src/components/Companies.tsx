import { useState } from "react";

import { useStore } from "../store";
import { Close, Plus } from "./Icons";
import { Avatar, Modal, toast } from "./ui";

// Компании на экране входа: этот портал, порталы из настроек сервера (PORTAL_LINKS)
// и добавленные вручную («+»). У каждой компании свой портал и свои данные.

interface Link { name: string; url: string }
const KEY = "portals";

function saved(): Link[] {
  try {
    return JSON.parse(localStorage.getItem(KEY) || "[]");
  } catch {
    return [];
  }
}

export default function Companies() {
  const company = useStore((s) => s.company);
  const [own, setOwn] = useState<Link[]>(saved);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const here = location.origin;
  const all = [...(company?.links || []), ...own].filter((l, i, a) => l.url !== here && a.findIndex((x) => x.url === l.url) === i);

  function store(list: Link[]) {
    setOwn(list);
    try { localStorage.setItem(KEY, JSON.stringify(list)); } catch { /* ignore */ }
  }
  function add() {
    let u = url.trim();
    if (!/^https?:\/\//.test(u)) u = `https://${u}`;
    try {
      u = new URL(u).origin;
    } catch {
      toast("Проверьте адрес портала");
      return;
    }
    store([...own.filter((l) => l.url !== u), { name: name.trim() || new URL(u).host, url: u }]);
    setAdding(false);
    setName("");
    setUrl("");
  }

  return (
    <div className="companies">
      <div className="section">Компании</div>
      <div className="co-row current">
        <Avatar id="here" name={company?.name || "Портал"} size={36} />
        <span>{company?.name || "Портал"}</span><small>этот портал</small>
      </div>
      {all.map((l) => (
        <div key={l.url} className="co-row" onClick={() => location.assign(l.url)}>
          <Avatar id={l.url} name={l.name} size={36} />
          <span>{l.name}</span><small>{new URL(l.url).host}</small>
          {own.some((x) => x.url === l.url) && (
            <button className="icon-btn" title="Убрать из списка" onClick={(e) => { e.stopPropagation(); store(own.filter((x) => x.url !== l.url)); }}>
              <Close width={16} />
            </button>
          )}
        </div>
      ))}
      <button className="co-row add" onClick={() => setAdding(true)}>
        <span className="co-plus"><Plus width={20} /></span><span>Добавить компанию</span>
      </button>
      {adding && (
        <Modal title="Добавить компанию" onClose={() => setAdding(false)} actions={<>
          <button className="btn flat" onClick={() => setAdding(false)}>Отмена</button>
          <button className="btn" disabled={!url.trim()} onClick={add}>Добавить</button>
        </>}>
          <label className="field-label">Название</label>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Например, основная компания" autoFocus />
          <label className="field-label">Адрес портала</label>
          <input className="input" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="portal.example.com" />
          <p className="hint">Адрес дают в компании. Вход в каждую компанию — по её QR-коду.</p>
        </Modal>
      )}
    </div>
  );
}
