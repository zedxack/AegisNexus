// @vitest-environment jsdom
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { setup, type Routes } from "../test-utils";
import { Knowledge } from "./Knowledge";

const row = (over: object = {}) => ({
  id: "k1", title: "db-01 xizmat oynasi", body: "Har yakshanba 02:00–04:00 UTC.", source: "manual", status: "draft", created_by: "tester",
  created_at: "2026-12-09T08:00:00Z", approved_by: null, approved_at: null, retired_by: null, retired_at: null, indexed: false, text_sha256: "a".repeat(64), ...over,
});
const base = (rows: object[]): Routes => ({
  "GET /assistant-status": { name: "Yordamchi-X", enabled: true, state: "ready", model_up: true, busy: false },
  "GET /assistant/knowledge": rows,
});
const sure = async (name: string) => {
  const d = await screen.findByRole("dialog", { hidden: true });
  fireEvent.click(within(d).getByRole("button", { name, hidden: true }));
};

describe("knowledge page", () => {
  it("a viewer only reads: no form, no decisions", async () => {
    const { show } = setup("viewer", base([row({ status: "approved", approved_by: "admin-1", approved_at: "2026-12-09T09:00:00Z", indexed: true })]));
    show(<Knowledge />);
    expect(await screen.findByText("db-01 xizmat oynasi")).toBeTruthy();
    expect(screen.getByText(/faqat tasdiqlangan bilimlarni/)).toBeTruthy();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Bekor qilish" })).toBeNull();
  });

  it("an operator proposes a draft but cannot approve or retire", async () => {
    const { calls, show } = setup("operator", { ...base([row()]), "POST /assistant/knowledge": row({ id: "k2" }) });
    show(<Knowledge />);
    expect(await screen.findByText("db-01 xizmat oynasi")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Tasdiqlash" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Bekor qilish" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Sarlavha"), { target: { value: "file-01 egasi" } });
    fireEvent.change(screen.getByLabelText(/^Matn/), { target: { value: "Arxiv jamoasi mas'ul." } });
    fireEvent.click(screen.getByRole("button", { name: "Qoralama sifatida yuborish" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ title: "file-01 egasi", body: "Arxiv jamoasi mas'ul." }));
    expect(await screen.findByText(/admin tasdiqlashi kerak/)).toBeTruthy();
    // the author may withdraw her own draft
    expect(screen.getByRole("button", { name: "Qoralamani oʻchirish" })).toBeTruthy();
  });

  it("an admin approves only after the confirmation, and is told when the index is missing", async () => {
    const { calls, show } = setup("admin", { ...base([row()]), "POST /assistant/knowledge/k1/approve": row({ status: "approved", indexed: false }) });
    show(<Knowledge />);
    fireEvent.click(await screen.findByRole("button", { name: "Tasdiqlash" }));
    expect(await screen.findByText(/Bilim tasdiqlansinmi/)).toBeTruthy();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    await sure("Tasdiqlash");
    await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.path === "/assistant/knowledge/k1/approve")?.body).toEqual({ text_sha256: "a".repeat(64) }));
    expect(await screen.findByText(/qidiruv indeksi yoʻq/)).toBeTruthy();
  });

  it("an admin retires with a confirmation, and shows a refusal from the server", async () => {
    const { show } = setup("admin", {
      ...base([row({ status: "approved", approved_by: "a", approved_at: "2026-12-09T09:00:00Z", indexed: true })]),
      "POST /assistant/knowledge/k1/retire": () => Response.json({ detail: "already retired" }, { status: 409 }),
    });
    show(<Knowledge />);
    fireEvent.click(await screen.findByRole("button", { name: "Bekor qilish" }));
    await sure("Bekor qilish");
    expect(await screen.findByText(/already retired/)).toBeTruthy();
  });
});
