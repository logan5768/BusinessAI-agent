import { useEffect, useRef } from "react";

import { emojiData } from "../emoji";

// Клавиатура эмодзи — emoji-mart с картинками iPhone из набора портала и русским поиском.
const I18N = {
  search: "Поиск эмодзи",
  search_no_results_1: "Ничего не нашлось",
  search_no_results_2: "Попробуйте другое слово",
  pick: "Выберите эмодзи",
  add_custom: "",
  categories: {
    activity: "Активность", custom: "Свои", flags: "Флаги", foods: "Еда и напитки",
    frequent: "Часто используемые", nature: "Животные и природа", objects: "Предметы",
    people: "Смайлики и люди", places: "Путешествия и места", search: "Результаты поиска", symbols: "Символы",
  },
  skins: {
    choose: "Оттенок кожи", 1: "Обычный", 2: "Светлый", 3: "Средне-светлый", 4: "Средний", 5: "Средне-тёмный", 6: "Тёмный",
  },
};

function dark() {
  const t = document.documentElement.getAttribute("data-theme");
  return t ? t === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
}

export default function EmojiPicker({ onSelect, fit }: { onSelect: (emoji: string) => void; fit?: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const pick = useRef(onSelect);
  pick.current = onSelect;
  useEffect(() => {
    let el: HTMLElement | null = null;
    let dead = false;
    Promise.all([import("emoji-mart"), emojiData()]).then(([{ Picker }, data]) => {
      if (dead || !box.current) return;
      const touch = window.matchMedia("(pointer: coarse)").matches;
      el = new Picker({
        data, i18n: I18N, locale: "ru", set: "apple", theme: dark() ? "dark" : "light",
        getImageURL: (_set: string, unified: string) => `/emoji/${unified}.png`,
        getSpritesheetURL: () => "/emoji/sheet-64.png",
        onEmojiSelect: (e: { native: string }) => pick.current(e.native),
        previewPosition: "none", skinTonePosition: "search", navPosition: "top", searchPosition: "sticky",
        perLine: 8, emojiSize: 26, emojiButtonSize: 38, maxFrequentRows: 2, dynamicWidth: !!fit, autoFocus: !touch,
      }) as unknown as HTMLElement;
      box.current.appendChild(el);
    });
    return () => {
      dead = true;
      el?.remove();
    };
  }, [fit]);
  return <div ref={box} className={`emoji-picker ${fit ? "fit" : ""}`} onMouseDown={(e) => e.target === e.currentTarget && e.preventDefault()} />;
}
