import { useEffect } from "react";
import { BrowserRouter, Route, Routes, useLocation } from "react-router-dom";

import ChatView from "./components/ChatView";
import Reminders from "./components/Reminders";
import Sidebar from "./components/Sidebar";
import { Spinner, Asks, Toasts } from "./components/ui";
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
