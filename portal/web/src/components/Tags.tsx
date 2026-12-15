import { useStore } from "../store";

// Цвета тегов = цвета шариков топиков отделов (одна палитра). Тег всегда рядом с сотрудником.
export const PALETTE = ["#e53935", "#fb8c00", "#fdd835", "#43a047", "#00acc1", "#1e88e5", "#8e24aa", "#d81b60",
  "#6d4c41", "#546e7a", "#7cb342", "#3949ab"];

export function useTagColor() {
  const tags = useStore((s) => s.company?.tags);
  return (name: string) => {
    const t = tags?.find((x) => x.name === name);
    return t ? PALETTE[t.color % PALETTE.length] : "#8a939c";
  };
}

/** Цветные теги сотрудника: отдел и особые теги. */
export function UserTags({ department, tags, small }: { department?: string | null; tags?: string[]; small?: boolean }) {
  const color = useTagColor();
  const all = [department, ...(tags || [])].filter(Boolean) as string[];
  if (!all.length) return null;
  return (
    <span className={`user-tags ${small ? "small" : ""}`}>
      {all.map((t) => <i key={t} style={{ "--c": color(t) } as React.CSSProperties}>{t}</i>)}
    </span>
  );
}
