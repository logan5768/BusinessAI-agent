import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { api } from "../api";
import { Spinner } from "../components/ui";

interface JoinInfo {
  kind: "group" | "personal" | "owner";
  level: number;
  company: string;
  departments: string[];
  logged_in_as: string | null;
  user_name?: string;
}

/** Страница по QR-приглашению: регистрация, вход на новом устройстве или повышение уровня. */
export default function Join() {
  const { token = "" } = useParams();
  const nav = useNavigate();
  const [info, setInfo] = useState<JoinInfo | null>(null);
  const [error, setError] = useState("");
  const [first, setFirst] = useState("");
  const [last, setLast] = useState("");
  const [dept, setDept] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.get<JoinInfo>(`/api/join/${token}`).then(setInfo).catch((e) => setError(e.message));
  }, [token]);

  async function submit(e?: FormEvent) {
    e?.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.post(`/api/join/${token}`, { first_name: first, last_name: last, department: dept || null });
      window.location.replace("/");
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  if (!info && !error) return <div className="auth"><Spinner /></div>;

  return (
    <div className="auth">
      <div className="card">
        <div className="logo">💬</div>
        {!info ? (
          <>
            <h1>Приглашение не работает</h1>
            <p className="hint">{error}</p>
            <button className="btn flat" onClick={() => nav("/")}>На главную</button>
          </>
        ) : info.logged_in_as && info.kind === "group" ? (
          <>
            <h1>{info.company}</h1>
            <p className="hint">Вы вошли как {info.logged_in_as}.</p>
            {info.level > 1 ? (
              <button className="btn block" disabled={busy} onClick={() => submit()}>Получить второй уровень доступа</button>
            ) : (
              <button className="btn block" onClick={() => nav("/")}>Открыть портал</button>
            )}
            {error && <div className="err">{error}</div>}
          </>
        ) : info.kind === "personal" ? (
          <>
            <h1>{info.company}</h1>
            <p className="hint">Вход на этом устройстве как <b>{info.user_name}</b>.</p>
            <button className="btn block" disabled={busy} onClick={() => submit()}>Войти</button>
            {error && <div className="err">{error}</div>}
          </>
        ) : (
          <>
            <h1>{info.company}</h1>
            <p className="hint">
              {info.kind === "owner" ? "Создание аккаунта владельца портала." : "Регистрация в рабочем пространстве компании."}
            </p>
            <form onSubmit={submit}>
              <label className="field-label">Имя</label>
              <input className="input" value={first} onChange={(e) => setFirst(e.target.value)} autoComplete="given-name" required maxLength={40} autoFocus />
              <label className="field-label">Фамилия</label>
              <input className="input" value={last} onChange={(e) => setLast(e.target.value)} autoComplete="family-name" required maxLength={40} />
              <label className="field-label">Отдел</label>
              <select className="input" value={dept} onChange={(e) => setDept(e.target.value)} required={info.kind !== "owner"}>
                <option value="">{info.kind === "owner" ? "Без отдела" : "Выберите отдел"}</option>
                {info.departments.map((d) => <option key={d}>{d}</option>)}
              </select>
              {error && <div className="err">{error}</div>}
              <button className="btn block" style={{ marginTop: 18 }} disabled={busy}>Войти в портал</button>
            </form>
          </>
        )}
      </div>
    </div>
  );
}
