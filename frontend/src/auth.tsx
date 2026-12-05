/**
 * Login state. The token lives in sessionStorage (cleared when the tab
 * closes) and every API call reads it through `getToken`, so signing out
 * immediately stops authenticated requests.
 */
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import { createApi, type Schemas } from "./api/client";

export type User = Schemas["UserOut"];
type Api = ReturnType<typeof createApi>;

const TOKEN_KEY = "claimpilot.token";
const USER_KEY = "claimpilot.user";

interface AuthState {
  user: User | null;
  api: Api;
  login: (email: string, password: string) => Promise<User>;
  logout: () => void;
}

const AuthContext = createContext<AuthState | null>(null);

function readUser(): User | null {
  const raw = sessionStorage.getItem(USER_KEY);
  if (!raw || !sessionStorage.getItem(TOKEN_KEY)) return null;
  try {
    return JSON.parse(raw) as User;
  } catch {
    return null;
  }
}

export function AuthProvider({ children, api: injected }: { children: ReactNode; api?: Api }) {
  const [user, setUser] = useState<User | null>(readUser);

  const logout = useCallback(() => {
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(USER_KEY);
    setUser(null);
  }, []);

  const api = useMemo(() => {
    if (injected) return injected;
    const created = createApi({ getToken: () => sessionStorage.getItem(TOKEN_KEY) });
    // An expired or revoked token signs the user out instead of leaving
    // every page showing a 401.
    created.client.use({
      onResponse({ response, request }) {
        if (response.status === 401 && !request.url.endsWith("/api/auth/login")) logout();
        return response;
      },
    });
    return created;
  }, [injected, logout]);

  const login = useCallback(
    async (email: string, password: string) => {
      const { data, error } = await api.client.POST("/api/auth/login", { body: { email, password } });
      if (!data) throw new Error(errorMessage(error, "Sign-in failed"));
      sessionStorage.setItem(TOKEN_KEY, data.access_token);
      sessionStorage.setItem(USER_KEY, JSON.stringify(data.user));
      setUser(data.user);
      return data.user;
    },
    [api],
  );

  const value = useMemo(() => ({ user, api, login, logout }), [user, api, login, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}

export function useApi(): Api {
  return useAuth().api;
}

export function getToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

/** Turn an API error body (FastAPI `detail`) into one readable line. */
export function errorMessage(error: unknown, fallback: string): string {
  if (error && typeof error === "object" && "detail" in error) {
    const detail = (error as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : ""))
        .filter(Boolean)
        .join("; ") || fallback;
    }
  }
  return fallback;
}

export const isStaff = (user: User | null) => user?.role === "reviewer" || user?.role === "admin";
