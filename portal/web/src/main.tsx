import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";
import { loadEmoji } from "./emoji";
import { useStore } from "./store";
import "./styles.css";

function applyTheme() {
  let theme = "light";
  try {
    theme = localStorage.getItem("theme") || "light";
  } catch {
    /* хранилище недоступно */
  }
  if (theme === "auto") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", theme);
  let festive = false;
  try { festive = localStorage.getItem("festive") === "newyear"; } catch { /* хранилище недоступно */ }
  if (festive && useStore.getState().company?.festive !== false) document.documentElement.setAttribute("data-festive", "newyear");
  else document.documentElement.removeAttribute("data-festive");
}
applyTheme();
loadEmoji();
window.addEventListener("portal:theme", applyTheme);
useStore.subscribe((s, prev) => { if (s.company?.festive !== prev.company?.festive) applyTheme(); });

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  // клик по уведомлению при открытом портале — переход к чату без перезагрузки
  navigator.serviceWorker.addEventListener("message", (e) => {
    if (e.data?.type === "navigate" && typeof e.data.url === "string") {
      window.history.pushState({}, "", e.data.url);
      window.dispatchEvent(new PopStateEvent("popstate"));
    }
  });
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
