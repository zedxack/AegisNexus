import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, type ReactNode } from "react";
import { ApiError, getJson, postJson, setCsrf, setUnauthorizedHandler } from "../api/client";
import type { Me } from "../api/types";

interface Auth {
  me: Me | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  sessionLost: () => void;
}
const Ctx = createContext<Auth | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["me"],
    queryFn: async ({ signal }) => {
      try { const m = await getJson<Me>("/auth/me", signal); setCsrf(m.csrf_token); return m; }
      catch (e) { if (e instanceof ApiError && e.status === 401) return null; throw e; }
    },
    retry: false, staleTime: Infinity,
  });
  const me = q.data ?? null;
  useEffect(() => { setCsrf(me?.csrf_token ?? null); }, [me]);

  const sessionLost = useCallback(() => {
    setCsrf(null);
    qc.setQueryData(["me"], null);
    qc.removeQueries({ predicate: (query) => query.queryKey[0] !== "me" });
  }, [qc]);
  useEffect(() => { setUnauthorizedHandler(sessionLost); return () => setUnauthorizedHandler(null); }, [sessionLost]);

  const value = useMemo<Auth>(() => ({
    me, loading: q.isPending, sessionLost,
    login: async (username, password) => {
      const next = await postJson<Me>("/auth/login", { username, password });
      setCsrf(next.csrf_token);
      qc.setQueryData(["me"], next);
    },
    logout: async () => {
      try { await postJson("/auth/logout"); } finally { sessionLost(); }
    },
  }), [me, q.isPending, qc, sessionLost]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): Auth {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}
