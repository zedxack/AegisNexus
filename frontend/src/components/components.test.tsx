// @vitest-environment jsdom
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Route, Routes } from "react-router";
import type { IncidentDetail, Series, ServerDetail as Detail } from "../api/types";
import { ServerDetail } from "../pages/ServerDetail";
import { setup } from "../test-utils";
import { ApprovalPanel } from "./ApprovalPanel";
import { KillSwitch } from "./KillSwitch";
import { LineChart } from "./LineChart";

const detail = (phase = "approval"): IncidentDetail => ({
  incident: { id: "inc-1", server_id: "s", hostname: "web-01", title: "t", severity: "critical", status: "open", detected_at: "2026-12-04T09:00:00Z", acknowledged_at: null, resolved_at: null, root_cause: null, watch_until: null },
  alerts: [], timeline: [], signal: null,
  protections: { autoremediation: { env_enabled: true, db_enabled: true, effective: true }, circuit_breaker_threshold: 3, servers: [], backend_command_types: [] },
  actions: [{
    id: "act-1", incident_id: "inc-1", server_id: "s", hostname: "web-01", playbook_key: "kill_cpu_hog", playbook_name: "CPU jarayonini toʻxtatish", risk_level: "L3",
    status: "pending_approval", phase, dry_run: false, requested_at: "2026-12-04T09:00:00Z", started_at: null, finished_at: null,
    approval_expires_at: new Date(Date.now() + 600_000).toISOString(), decided_by: null, reason: null, error: null, post_check_passed: null, steps: [],
  }],
});
const decided = { ok: true, message: "ok", status: "approved", watch_until: null };

describe("two-step L3 approval", () => {
  const approveButton = () => screen.getByRole("button", { name: "Tasdiqlash" });

  it("stays disabled until the box is ticked, then calls the one approve endpoint", async () => {
    const { calls, show } = setup("operator", { "POST /actions/act-1/approve": decided });
    show(<ApprovalPanel detail={detail()} />);
    await waitFor(() => expect(approveButton()).toHaveProperty("disabled", true));
    expect(screen.getByRole("button", { name: "Rad etish" })).toHaveProperty("disabled", false);
    fireEvent.click(approveButton());
    expect(calls.filter((c) => c.method === "POST")).toEqual([]);
    fireEvent.click(screen.getByRole("checkbox"));
    expect(approveButton()).toHaveProperty("disabled", false);
    fireEvent.click(approveButton());
    // once sent, a second press is impossible until the API reports the new state
    await waitFor(() => expect(screen.getByRole("button", { name: "Rad etish" })).toHaveProperty("disabled", true));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual(["/actions/act-1/approve"]));
  });

  it("rejects without the box", async () => {
    const { calls, show } = setup("admin", { "POST /actions/act-1/reject": { ...decided, status: "rejected" } });
    show(<ApprovalPanel detail={detail()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Rad etish" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual(["/actions/act-1/reject"]));
  });

  it("names the process that would be stopped, for the pending action only", async () => {
    const asked = (id: number, entity_id: string, line: string) => ({
      id, ts: "2026-12-04T09:01:00Z", actor_type: "system", actor_id: "responder", action: "action.awaiting_approval", entity_type: "action", entity_id, details: { timeout_seconds: 600, plan: [line] },
    });
    const { show } = setup("operator", {});
    show(<ApprovalPanel detail={{ ...detail(), timeline: [asked(1, "act-0", "nginx (pid 7) to'xtatiladi"), asked(2, "act-1", "sh (pid 1672), CPU 46.5% to'xtatiladi")] }} />);
    await screen.findByText("sh (pid 1672), CPU 46.5% to'xtatiladi");
    expect(screen.queryByText(/pid 7/)).toBeNull();
  });

  it("without an approval shows the repair, not the skipped snapshot", async () => {
    const d = detail();
    const done = { ...d.actions[0]!, status: "succeeded", phase: "done", risk_level: "L1" as const, approval_expires_at: null };
    const { show } = setup("operator", {});
    show(<ApprovalPanel detail={{ ...d, actions: [
      { ...done, id: "act-2", status: "skipped", reason: "rate_limit", playbook_key: "collect_diagnostics", steps: [{ type: "diagnostics.collect", params: {} }] },
      { ...done, playbook_key: "restart_failed_service", steps: [{ type: "service.restart", params: { service: "nginx" } }] },
    ] }} />);
    await screen.findByText("restart_failed_service");
    expect(screen.queryByText("collect_diagnostics")).toBeNull();
  });

  it("offers a viewer nothing to press", async () => {
    const { show } = setup("viewer", {});
    show(<ApprovalPanel detail={detail()} />);
    await screen.findByText(/operator yoki administrator kerak/);
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("offers nothing while the dry-run is still running", async () => {
    const { show } = setup("operator", {});
    show(<ApprovalPanel detail={detail("dry_run")} />);
    await screen.findAllByText("Hali bajarilmagan");
    expect(screen.queryByRole("button", { name: "Tasdiqlash" })).toBeNull();
  });
});

describe("kill switch", () => {
  const on = { env_enabled: true, db_enabled: true, effective: true };

  it("admin: nothing is sent before the dialog is confirmed", async () => {
    const { calls, show } = setup("admin", { "PUT /autoremediation": { ...on, db_enabled: false, effective: false } });
    show(<KillSwitch state={on} role="admin" />);
    fireEvent.click(screen.getByRole("button", { name: "Avtomatik javobni oʻchirish" }));
    expect(screen.getByRole("dialog").textContent).toContain("oʻchirilsinmi?");
    fireEvent.click(screen.getByRole("button", { name: "Bekor qilish" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.filter((c) => c.method === "PUT")).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Avtomatik javobni oʻchirish" }));
    fireEvent.click(screen.getByRole("button", { name: "Ha, oʻzgartirilsin" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toEqual([{ method: "PUT", path: "/autoremediation", body: { enabled: false } }]));
  });

  it("operator and viewer get the reason, not a button", () => {
    const { show } = setup("operator", {});
    show(<><KillSwitch state={on} role="operator" /><KillSwitch compact state={on} role="viewer" /></>);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("Faqat administrator oʻzgartira oladi.")).toBeTruthy();
  });

  it("env=false wins even for an admin", () => {
    const { show } = setup("admin", {});
    const off = { env_enabled: false, db_enabled: true, effective: false };
    show(<><KillSwitch state={off} role="admin" /><KillSwitch compact state={off} role="admin" /></>);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText(/AUTOREMEDIATION_ENABLED=false/)).toBeTruthy();
  });
});

describe("server page", () => {
  it("hides information rows that have no value", async () => {
    const detail: Detail = {
      server: { id: "s", hostname: "web-01", display_name: null, role: "web", os_info: null, agent_version: "0.5.0", status: "online", last_seen_at: null, auto_remediation_paused: false, auto_remediation_paused_reason: null, ip_address: "", health: "healthy" },
      latest: [], firing_alerts: [], open_incident: null,
    };
    const { show } = setup("viewer", { "GET /servers": [], "GET /servers/web-01": detail, "GET /playbooks": [], "GET /overview": { pending_approvals: [] } });
    show(<Routes><Route path="/servers/:hostname" element={<ServerDetail />} /></Routes>, "/servers/web-01");
    await screen.findByText("0.5.0");
    for (const gone of ["OS", "IP", "Oxirgi signal"]) expect(screen.queryByText(gone, { selector: ".kv span" })).toBeNull();
    expect(screen.getByText("Agent", { selector: ".kv span" })).toBeTruthy();
  });

  it("labels the static threshold lines of a small chart", () => {
    const series: Series = {
      hostname: "web-01", metric: "disk.used_percent", label: "/", range: "1h", step_seconds: 15, alerts: [], band: null, forecast: null,
      points: [{ ts: "2026-12-08T00:00:00Z", value: 36, band: null }, { ts: "2026-12-08T00:00:15Z", value: 36, band: null }],
      thresholds: [{ rule_key: "disk_warn", op: ">", threshold: 85, severity: "warning" }, { rule_key: "disk_crit", op: ">", threshold: 95, severity: "critical" }],
    };
    const { show } = setup("viewer", {});
    show(<LineChart series={series} title="Disk /" compact height={80} />);
    expect(screen.getByText(/disk_warn.*85/)).toBeTruthy();
    expect(screen.getByText(/disk_crit.*95/)).toBeTruthy();
  });
});
