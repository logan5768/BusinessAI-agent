import { useEffect } from "react";
import { BrowserRouter, Route, Routes, useLocation, useNavigate, useParams } from "react-router-dom";

import { api } from "./api";

import ChatView from "./components/ChatView";
import Reminders from "./components/Reminders";
import Sidebar from "./components/Sidebar";
import { Spinner, Asks, Toasts, toast } from "./components/ui";
import Admin from "./pages/Admin";
import Join from "./pages/Join";
import SettingsPage from "./pages/Settings";
import Welcome from "./pages/Welcome";
import { useStore } from "./store";
import { connect } from "./ws";

function Shell() {
  const { me, meLoaded, loadMe, loadChats } = useStore();
  const loc = useLocation();

  useEffect(() => {
    loadMe().catch(() => {});
  }, [loadMe]);

  useEffect(() => {
    if (!me) return;
    loadChats().catch(() => {});
    connect();
  }, [me, loadChats]);

  if (!meLoaded) return <div className="auth"><Spinner /></div>;
  if (!me) return <Welcome />;

  const inMain = loc.pathname !== "/";
  return (
    <div className={`app ${inMain ? "in-chat" : ""}`}>
      <Sidebar />
      <main className="main">
        <Routes>
          <Route path="/chat/:id" element={<ChatView />} />
          <Route path="/go/:kind/:id" element={<GoToSource />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/admin" element={<Admin />} />
          <Route path="*" element={<div className="empty-main"><span>Выберите чат</span></div>} />
        </Routes>
      </main>
      <Reminders />
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/join/:token" element={<Join />} />
        <Route path="*" element={<Shell />} />
      </Routes>
      <Toasts />
      <Asks />
    </BrowserRouter>
  );
}


/** Ссылка на источник из ответа помощника (/go/m/123 — сообщение, /go/a/45 — файл): открыть чат на этом месте,
 *  если у сотрудника есть доступ; иначе — сказать и вернуться. */
function GoToSource() {
  const { kind, id } = useParams();
  const nav = useNavigate();
  useEffect(() => {
    api.get<{ chat_id: number; topic_id: number | null; message_id: number }>(`/api/goto?${kind === "a" ? "a" : "m"}=${id}`)
      .then((r) => nav(`/chat/${r.chat_id}?${r.topic_id ? `topic=${r.topic_id}&` : ""}msg=${r.message_id}`, { replace: true }))
      .catch(() => { toast("Источник недоступен: сообщение удалено или вам не видно"); nav(-1); });
  }, [kind, id, nav]);
  return <div className="empty-main"><span>Открываю…</span></div>;
}
