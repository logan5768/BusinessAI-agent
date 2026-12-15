import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";
import { loadEmoji } from "./emoji";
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
}
applyTheme();
loadEmoji();
window.addEventListener("portal:theme", applyTheme);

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
