import { useState, type FormEvent } from "react";
import { Navigate, useLocation } from "react-router";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/auth";
import { usePageTitle } from "../components/ui";
import { s } from "../strings";

export function Login() {
  usePageTitle(s.login.title);
  const { me, login, loading } = useAuth();
  const loc = useLocation();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (me) return <Navigate to={(loc.state as { from?: string } | null)?.from ?? "/"} replace />;

  const submit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username.trim(), password);
    } catch (err) {
      if (err instanceof ApiError) setError(err.status === 429 ? s.login.throttled(err.retryAfter ?? 300) : err.status === 401 ? s.login.badCredentials : s.login.networkError);
      else setError(s.login.networkError);
      setBusy(false);
    }
  };

  return (
    <div className="loginpage">
      <form className="logincard card" onSubmit={(e) => void submit(e)} aria-labelledby="login-h">
        <div className="brand"><span className="logo" aria-hidden="true">A</span><span>{s.appName}</span></div>
        <div style={{ display: "grid", gap: 6 }}>
          <h1 id="login-h" style={{ fontSize: 20, fontWeight: 600 }}>{s.login.title}</h1>
          <p className="small mute">{s.login.subtitle}</p>
        </div>
        <div className="field">
          <label htmlFor="username">{s.login.username}</label>
          <input id="username" className="input" name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} required
            value={username} onChange={(e) => setUsername(e.target.value)} aria-invalid={error ? true : undefined} />
        </div>
        <div className="field">
          <label htmlFor="password">{s.login.password}</label>
          <input id="password" className="input" name="password" type="password" autoComplete="current-password" required
            value={password} onChange={(e) => setPassword(e.target.value)} aria-invalid={error ? true : undefined} aria-describedby={error ? "login-err" : undefined} />
        </div>
        {error && <div className="note crit" role="alert" id="login-err">{error}</div>}
        <button type="submit" className="btn primary" disabled={busy || loading}>{busy ? s.login.submitting : s.login.submit}</button>
        <p className="small dim">{s.login.hint}</p>
      </form>
    </div>
  );
}
