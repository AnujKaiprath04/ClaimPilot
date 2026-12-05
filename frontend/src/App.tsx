import { Navigate, Route, Routes, useLocation } from "react-router";
import type { ReactNode } from "react";
import { isStaff, useAuth } from "./auth";
import { Layout } from "./components/Layout";
import { Login } from "./pages/Login";
import { ClaimStatusPage } from "./pages/claimant/ClaimStatus";
import { MyClaims } from "./pages/claimant/MyClaims";
import { NewClaim } from "./pages/claimant/NewClaim";
import { AuditExplorer } from "./pages/ops/Audit";
import { AllClaims } from "./pages/ops/AllClaims";
import { Dashboard } from "./pages/ops/Dashboard";
import { EvalCenter } from "./pages/ops/Evals";
import { Queue } from "./pages/reviewer/Queue";
import { Workbench } from "./pages/reviewer/Workbench";

function RequireAuth({ staff, children }: { staff: boolean; children: ReactNode }) {
  const { user } = useAuth();
  const location = useLocation();
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (staff !== isStaff(user)) return <Navigate to="/" replace />;
  return children;
}

function Home() {
  const { user } = useAuth();
  if (!user) return <Navigate to="/login" replace />;
  return <Navigate to={isStaff(user) ? "/review" : "/my/claims"} replace />;
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/" element={<Home />} />
      <Route element={<RequireAuth staff={false}><Layout /></RequireAuth>}>
        <Route path="/my/claims" element={<MyClaims />} />
        <Route path="/my/claims/new" element={<NewClaim />} />
        <Route path="/my/claims/:claimNumber" element={<ClaimStatusPage />} />
      </Route>
      <Route element={<RequireAuth staff><Layout /></RequireAuth>}>
        <Route path="/review" element={<Queue />} />
        <Route path="/claims" element={<AllClaims />} />
        <Route path="/claims/:claimNumber" element={<Workbench />} />
        <Route path="/ops" element={<Dashboard />} />
        <Route path="/evals" element={<EvalCenter />} />
        <Route path="/audit" element={<AuditExplorer />} />
        <Route path="/audit/:claimNumber" element={<AuditExplorer />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
