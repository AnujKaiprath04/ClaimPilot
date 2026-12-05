import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router";
import { createApi } from "../api/client";
import { AuthProvider, type User } from "../auth";

export function renderApp(ui: ReactElement, { route = "/", user }: { route?: string; user?: User } = {}) {
  if (user) {
    sessionStorage.setItem("claimpilot.token", "test-token");
    sessionStorage.setItem("claimpilot.user", JSON.stringify(user));
  }
  const api = createApi({ baseUrl: "http://test", getToken: () => sessionStorage.getItem("claimpilot.token") });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider api={api}>
        <MemoryRouter initialEntries={[route]}>{ui}</MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}
