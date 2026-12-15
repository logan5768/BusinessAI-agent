import { useEffect, useState } from "react";

import { api } from "../api";
import type { Attachment } from "../types";
import { Close, Download } from "./Icons";
import { Spinner } from "./ui";

// Просмотр документа в портале: PDF — встроенным просмотрщиком браузера, Excel/CSV — таблицей,
// Word/PowerPoint/текст — текстом. Скачать можно всегда.

const EXT = /\.(pdf|xlsx|csv|tsv|docx|pptx|txt|md|log|json|xml|ya?ml)$/i;
export const canPreview = (a: Attachment) => EXT.test(a.filename) || a.mime === "application/pdf";

interface Preview {
  kind: "pdf" | "table" | "text" | "none";
  sheets?: { name: string; rows: string[][] }[];
  paragraphs?: { text: string; heading: boolean }[];
}

export default function DocViewer({ a, onClose }: { a: Attachment; onClose: () => void }) {
  const [p, setP] = useState<Preview | null>(null);
  const [sheet, setSheet] = useState(0);
  useEffect(() => {
    api.get<Preview>(`/api/files/${a.id}/preview`).then(setP).catch(() => setP({ kind: "none" }));
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [a.id, onClose]);
  const rows = p?.sheets?.[sheet]?.rows || [];
  const width = Math.max(0, ...rows.map((r) => r.length));
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="doc-viewer" role="dialog">
        <div className="dv-top">
          <b title={a.filename}>{a.filename}</b>
          <a className="icon-btn" href={`${a.url}?download=1`} download={a.filename} title="Скачать"><Download /></a>
          <button className="icon-btn" onClick={onClose} title="Закрыть"><Close /></button>
        </div>
        {p?.kind === "table" && (p.sheets?.length || 0) > 1 && (
          <div className="dv-tabs">
            {p.sheets!.map((s, i) => <button key={i} className={`chip ${i === sheet ? "on" : ""}`} onClick={() => setSheet(i)}>{s.name}</button>)}
          </div>
        )}
        <div className="dv-body">
          {!p ? <Spinner />
            : p.kind === "pdf" ? <iframe src={a.url} title={a.filename} />
            : p.kind === "table" ? (
              <table className="dv-table">
                <tbody>
                  {rows.map((r, i) => (
                    <tr key={i}><th>{i + 1}</th>{Array.from({ length: width }, (_, j) => <td key={j}>{r[j] ?? ""}</td>)}</tr>
                  ))}
                </tbody>
              </table>
            )
            : p.kind === "text" ? (
              <div className="dv-text">
                {p.paragraphs!.map((x, i) => x.heading ? <h4 key={i}>{x.text}</h4> : <p key={i}>{x.text || " "}</p>)}
              </div>
            )
            : <div className="dv-none">Предпросмотр для этого файла недоступен — скачайте его.</div>}
        </div>
      </div>
    </div>
  );
}
