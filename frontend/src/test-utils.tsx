// Component tests only: render with the real providers and a fetch that answers per route, so the
// component's own requests (method, path, body) can be asserted. No component is mocked.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, vi } from "vitest";
import { AssistantProvider } from "./components/assistant/AssistantProvider";
import { AuthProvider } from "./auth/auth";
import type { Role } from "./api/types";

export interface Call { method: string; path: string; body: unknown }
export type Routes = Record<string, unknown | ((body: unknown) => Response)>;

export function setup(role: Role, routes: Routes): { calls: Call[]; show: (ui: ReactNode, url?: string) => void } {
  const calls: Call[] = [];
  const table: Routes = { "GET /auth/me": { username: "tester", role, csrf_token: "t" }, ...routes };
  vi.stubGlobal("fetch", (input: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const path = String(input).replace("/api/v1", "");
    const body: unknown = init?.body instanceof Blob ? init.body : init?.body ? JSON.parse(init.body as string) : undefined;
    calls.push({ method, path, body });
    const hit = table[`${method} ${path}`] ?? table[`${method} ${path.split("?")[0]}`];
    if (typeof hit === "function") return Promise.resolve((hit as (b: unknown) => Response)(body));
    return Promise.resolve(hit === undefined ? Response.json({ detail: "not in the test table" }, { status: 404 }) : Response.json(hit));
  });
  // jsdom has <dialog> but not its modal methods
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false; };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const show = (ui: ReactNode, url = "/"): void => {
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[url]}>
          <AuthProvider><AssistantProvider>{ui}</AssistantProvider></AuthProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
  };
  return { calls, show };
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
