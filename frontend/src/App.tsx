import { lazy, Suspense } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router";
import { useAuth } from "./auth/auth";
import { Layout } from "./components/Layout";
import { LoadingState, usePageTitle } from "./components/ui";
import { Login } from "./pages/Login";
import { Overview } from "./pages/Overview";
import { s } from "./strings";

// Heavier / rarer screens are split out so the first paint stays small.
const ServerDetail = lazy(() => import("./pages/ServerDetail").then((m) => ({ default: m.ServerDetail })));
const Incidents = lazy(() => import("./pages/Incidents").then((m) => ({ default: m.Incidents })));
const IncidentPage = lazy(() => import("./pages/IncidentPage").then((m) => ({ default: m.IncidentPage })));
const Actions = lazy(() => import("./pages/Actions").then((m) => ({ default: m.Actions })));
const ActionPage = lazy(() => import("./pages/Actions").then((m) => ({ default: m.ActionPage })));
const Playbooks = lazy(() => import("./pages/Playbooks").then((m) => ({ default: m.Playbooks })));
const Protections = lazy(() => import("./pages/Protections").then((m) => ({ default: m.Protections })));
const Experiments = lazy(() => import("./pages/Experiments").then((m) => ({ default: m.Experiments })));
const Assistant = lazy(() => import("./pages/Assistant").then((m) => ({ default: m.Assistant })));
const Knowledge = lazy(() => import("./pages/Knowledge").then((m) => ({ default: m.Knowledge })));

function NotFound() {
  usePageTitle(s.states.notFoundTitle);
  return (
    <div className="empty"><h2>{s.states.notFoundTitle}</h2><span className="small">{s.states.notFoundBody}</span><Link className="btn" to="/">{s.nav.overview}</Link></div>
  );
}

function Protected() {
  const { me, loading } = useAuth();
  const loc = useLocation();
  if (loading) return <div style={{ padding: 24 }}><LoadingState /></div>;
  if (!me) return <Navigate to="/login" replace state={{ from: loc.pathname + loc.search }} />;
  return <Layout />;
}

export function App() {
  return (
    <Suspense fallback={<div style={{ padding: 24 }}><LoadingState /></div>}>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route element={<Protected />}>
          <Route index element={<Overview />} />
          <Route path="servers" element={<ServerDetail />} />
          <Route path="servers/:hostname" element={<ServerDetail />} />
          <Route path="incidents" element={<Incidents />} />
          <Route path="incidents/:id" element={<IncidentPage />} />
          <Route path="actions" element={<Actions />} />
          <Route path="actions/:id" element={<ActionPage />} />
          <Route path="playbooks" element={<Playbooks />} />
          <Route path="protections" element={<Protections />} />
          <Route path="experiments" element={<Experiments />} />
          <Route path="assistant" element={<Assistant />} />
          <Route path="assistant/knowledge" element={<Knowledge />} />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </Suspense>
  );
}
