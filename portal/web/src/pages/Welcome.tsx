import { useState, type FormEvent } from "react";

import { api } from "../api";
import { useStore } from "../store";

/** Экран без входа: подсказка про QR и вход с нового устройства по коду. */
export default function Welcome() {
  const company = useStore((s) => s.company);
  const [step, setStep] = useState<"start" | "name" | "code">("start");
  const [first, setFirst] = useState("");
  const [last, setLast] = useState("");
  const [requestId, setRequestId] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function askCode(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const r = await api.post<{ request_id: string }>("/api/auth/link/start", { first_name: first, last_name: last });
      setRequestId(r.request_id);
      setStep("code");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function confirm(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.post("/api/auth/link/confirm", { request_id: requestId, code });
      window.location.replace("/");
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="auth">
      <div className="card">
        <div className="logo">💬</div>
        <h1>{company?.name || "Портал"}</h1>
        {step === "start" && (
          <>
            <p className="hint">Чтобы зарегистрироваться, отсканируйте QR-код, который выдаёт администратор.</p>
            <button className="btn block" style={{ marginTop: 24 }} onClick={() => setStep("name")}>
              Я уже вхожу на другом устройстве
            </button>
          </>
        )}
        {step === "name" && (
          <form onSubmit={askCode}>
            <p className="hint center">Код для входа придёт в портал на устройство, где вы уже вошли.</p>
            <label className="field-label">Имя</label>
            <input className="input" value={first} onChange={(e) => setFirst(e.target.value)} required autoFocus />
            <label className="field-label">Фамилия</label>
            <input className="input" value={last} onChange={(e) => setLast(e.target.value)} required />
            {error && <div className="err">{error}</div>}
            <button className="btn block" style={{ marginTop: 18 }} disabled={busy}>Получить код</button>
            <button type="button" className="btn flat block" onClick={() => setStep("start")}>Назад</button>
          </form>
        )}
        {step === "code" && (
          <form onSubmit={confirm}>
            <p className="hint center">
              Откройте портал на другом устройстве: код пришёл в «Служебные уведомления». Код действует 5 минут.
            </p>
            <input className="input code-input" inputMode="numeric" maxLength={5} value={code}
                   onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} autoFocus required />
            {error && <div className="err">{error}</div>}
            <button className="btn block" style={{ marginTop: 18 }} disabled={busy || code.length !== 5}>Войти</button>
            <button type="button" className="btn flat block" onClick={() => { setStep("name"); setCode(""); }}>
              Запросить новый код
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
