// Shapes of /api/v1 responses (docs/api.md). Timestamps are ISO-8601 strings.

export type Role = "viewer" | "operator" | "admin";
export interface Me { username: string; role: Role; csrf_token: string }

export type Health = "healthy" | "warning" | "critical" | "offline" | "maintenance" | "unknown";
export type Severity = "info" | "warning" | "critical";
export type RiskLevel = "L1" | "L2" | "L3";

export interface Autoremediation { env_enabled: boolean; db_enabled: boolean; effective: boolean }

export interface IncidentRow {
  id: string; hostname: string; title: string; severity: Severity; status: string;
  detected_at: string; resolved_at: string | null; watch_until: string | null;
  alert_count: number; pending_approvals: number;
}

export interface ActionRow {
  id: string; incident_id: string | null; server_id: string; hostname: string;
  playbook_key: string; playbook_name: string; risk_level: RiskLevel; status: string; phase: string;
  dry_run: boolean; requested_at: string; started_at: string | null; finished_at: string | null;
  approval_expires_at: string | null; decided_by: string | null; reason: string | null;
  error: string | null; post_check_passed: boolean | null;
  steps: { type: string; params: Record<string, unknown> }[] | null;
}

export interface PlanEntry { type?: string; status?: string; exit_code?: number | null; output?: unknown; error?: string | null; [k: string]: unknown }
export interface ActionDetail extends ActionRow {
  plan: PlanEntry[]; post_check: unknown; output: string | null;
  output_json: { type: string; status: string; output: unknown; error: string | null }[] | null;
  approval_text: string | null;
}

export interface Kpi {
  key: string; unit: string; source: string;
  value: number | null | { n: number; detected: number };
}

export interface Overview {
  generated_at: string;
  fleet: { total: number } & Record<Health, number>;
  last_data_age_s: number | null;
  active_incidents: IncidentRow[];
  pending_approvals: ActionRow[];
  autoremediation: Autoremediation;
  kpis: Kpi[];
}

export interface MetricSummary { value: number | null; spark: number[] }
export interface ServerRow {
  id: string; hostname: string; display_name: string | null; role: string | null; status: string;
  last_seen_at: string | null; auto_remediation_paused: boolean; note: string | null;
  firing_alerts: number; health: Health;
  metrics: Record<"cpu" | "mem" | "disk" | "net", MetricSummary>;
}

export interface FiringAlert {
  id: string; rule_key: string; metric: string; label: string; severity: Severity; detector: string;
  message: string; observed_value: number | null; threshold_value: number | null;
  started_at: string; incident_id: string | null;
}
export interface ServerDetail {
  server: {
    id: string; hostname: string; display_name: string | null; role: string | null;
    os_info: string | null; agent_version: string | null; status: string; last_seen_at: string | null;
    auto_remediation_paused: boolean; auto_remediation_paused_reason: string | null;
    ip_address: string | null; health: Health;
  };
  latest: { metric: string; label: string; ts: string; value: number }[];
  firing_alerts: FiringAlert[];
  open_incident: { id: string; title: string; severity: Severity; status: string; detected_at: string; watch_until: string | null } | null;
}

export interface Band { expected: number; sigma: number; lo: number; hi: number }
export interface SeriesPoint { ts: string; value: number; band: Band | null }
export interface SeriesAlert { id: string; rule_key: string; detector: string; state: string; severity: Severity; started_at: string; first_breach_at: string | null; resolved_at: string | null }
export interface Forecast {
  qualifies: boolean; eta_seconds: number | null; eta_at: string | null; limit_percent: number;
  level: number; slope_pph: number; positive_fraction: number; n: number; window_seconds: number; method: string;
}
export interface Series {
  hostname: string; metric: string; label: string; range: string; step_seconds: number;
  points: SeriesPoint[]; alerts: SeriesAlert[];
  band: { kind: "current_baseline"; detector: string; k: number; ready: boolean; samples: number } | null;
  forecast: Forecast | null;
  /** static rules watching this series (warn / crit arcs on the gauges) */
  thresholds: { rule_key: string; op: string; threshold: number; severity: string }[];
}

export interface IncidentAlert {
  id: string; rule_key: string; metric: string; label: string; severity: Severity; detector: string;
  state: string; message: string; observed_value: number | null; threshold_value: number | null;
  first_breach_at: string | null; started_at: string; resolved_at: string | null;
}
export interface AuditEntry {
  id: number; ts: string; actor_type: string; actor_id: string | null; action: string;
  entity_type: string; entity_id: string | null; details: Record<string, unknown> | null;
}
export interface Signal {
  metric: string; label: string; observed: number | null; threshold: number | null;
  current?: number; expected?: number; sigma?: number; deviation_sigma?: number;
}
export interface Protections {
  autoremediation: Autoremediation;
  circuit_breaker_threshold: number;
  servers: { hostname: string; paused: boolean; reason: string | null; paused_at: string | null; cooldown_remaining_s: number }[];
  backend_command_types: string[];
}
export interface IncidentDetail {
  incident: {
    id: string; server_id: string; hostname: string; title: string; severity: Severity; status: string;
    detected_at: string; acknowledged_at: string | null; resolved_at: string | null;
    root_cause: string | null; watch_until: string | null;
  };
  alerts: IncidentAlert[]; actions: ActionRow[]; timeline: AuditEntry[];
  signal: Signal | null; protections: Protections;
}

export interface Playbook {
  key: string; name: string; description: string | null; risk_level: RiskLevel; version: number;
  enabled: boolean; runs_24h: number; succeeded_24h: number;
  definition: {
    trigger?: { rule_keys?: string[]; label_glob?: string; min_severity?: string };
    steps?: { type: string; params?: Record<string, unknown> }[];
    post_check?: { within_seconds?: number; expect?: unknown } | null;
    applies_to_roles?: string[]; cooldown_seconds?: number; max_runs_per_hour?: number;
    approval_timeout_seconds?: number | null;
  };
}

export interface Experiment {
  name: string; files: string[]; has_summary: boolean;
  metrics: {
    injections?: number; mode?: string; obvious?: { n: number; detected: number };
    subtle?: { n: number; detected: number }; mttd_median_s?: number | null;
    mttr_median_s?: number | null; mttr_n?: number; alerts_by_detector?: Record<string, number>;
  } | null;
}

export interface DecisionResult { ok: boolean; message: string; status: string | null; watch_until: string | null }
export interface StreamEvent { id: string; status: string; hostname: string; extra: string | null; phase: string | null }
