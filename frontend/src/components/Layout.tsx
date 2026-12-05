import { NavLink, Outlet } from "react-router";
import { isStaff, useAuth } from "../auth";

const link = ({ isActive }: { isActive: boolean }) => `nav-link${isActive ? " active" : ""}`;

export function Layout() {
  const { user, logout } = useAuth();
  if (!user) return null;
  const staff = isStaff(user);
  return (
    <div className="shell">
      <nav className="sidebar" aria-label="Main">
        <div className="brand"><span className="brand-mark">CP</span>ClaimPilot</div>
        {staff ? (
          <>
            <div className="nav-section">Review</div>
            <NavLink to="/review" className={link}>Review queue</NavLink>
            <NavLink to="/claims" className={link}>All claims</NavLink>
            <div className="nav-section">Operations</div>
            <NavLink to="/ops" className={link}>Dashboard</NavLink>
            <NavLink to="/evals" className={link}>Eval center</NavLink>
            <NavLink to="/audit" className={link}>Audit explorer</NavLink>
          </>
        ) : (
          <>
            <NavLink to="/my/claims" end className={link}>My claims</NavLink>
            <NavLink to="/my/claims/new" className={link}>New claim</NavLink>
          </>
        )}
        <div className="sidebar-footer">
          <strong>{user.full_name}</strong>
          <span className="muted small">{user.email} · {user.role}</span>
          <button style={{ marginTop: 8 }} onClick={logout}>Sign out</button>
        </div>
      </nav>
      <main>
        <Outlet />
      </main>
    </div>
  );
}
