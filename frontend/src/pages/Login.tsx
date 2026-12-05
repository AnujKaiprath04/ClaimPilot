import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";
import { isStaff, useAuth } from "../auth";

// Seeded by `make seed` for local development only.
const DEMO = ["claimant@claimpilot.local", "reviewer@claimpilot.local", "admin@claimpilot.local"];

export function Login() {
  const { user, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (user) return <Navigate to="/" replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const signedIn = await login(email.trim(), password);
      const from = (location.state as { from?: string } | null)?.from;
      navigate(from ?? (isStaff(signedIn) ? "/review" : "/my/claims"), { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <form className="card login-card" onSubmit={submit}>
        <div className="brand" style={{ padding: "0 0 12px" }}><span className="brand-mark">CP</span>ClaimPilot</div>
        <h1>Sign in</h1>
        <p className="muted">Health claims, checked against the policy wording.</p>
        <div className="field">
          <label htmlFor="email">Email</label>
          <input id="email" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="password">Password</label>
          <input id="password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>
        {error ? <div className="alert error" role="alert" style={{ marginBottom: 12 }}>{error}</div> : null}
        <button className="primary" type="submit" disabled={busy} style={{ width: "100%", justifyContent: "center" }}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        {import.meta.env.DEV ? (
          <div className="demo-users muted">
            Demo users (password from <code>SEED_PASSWORD</code>):<br />
            {DEMO.map((d) => (
              <button type="button" key={d} onClick={() => setEmail(d)}>{d.split("@")[0]}</button>
            ))}
          </div>
        ) : null}
      </form>
    </div>
  );
}
