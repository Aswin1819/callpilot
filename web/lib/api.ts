/**
 * Small typed client for the CallPilot REST API.
 *
 * The types mirror the JSON the FastAPI backend returns. Datetimes arrive as
 * ISO strings ending in "Z" and are kept as strings here; format them at the
 * edge (see lib/format.ts).
 */
import { API_URL } from "./config";

// ---------------------------------------------------------------------------
// Shared enums
// ---------------------------------------------------------------------------

export type CampaignKind = "renewal_reminder" | "missing_documents" | "premium_due";
export type CampaignStatus = "draft" | "running" | "paused" | "done";
export type TaskStatus = "queued" | "in_progress" | "completed" | "blocked" | "exhausted" | "callback_due";
export type GateRule =
  | "ok"
  | "finished"
  | "campaign_inactive"
  | "dnc"
  | "retry_limit"
  | "too_soon"
  | "recently_called"
  | "bad_timezone"
  | "outside_hours"
  | "busy";
export type Outcome =
  | "renewed"
  | "declined"
  | "callback_scheduled"
  | "wants_human"
  | "wrong_person"
  | "do_not_call"
  | "voicemail"
  | "no_outcome";
export type Severity = "info" | "warn" | "block" | "violation";
export type Channel = "browser" | "simulated" | "twilio";

// ---------------------------------------------------------------------------
// Response shapes
// ---------------------------------------------------------------------------

export interface AppConfig {
  llm: string;
  llm_model: string;
  stt: string;
  tts: string;
  telephony: string;
  voice_ws: string;
  voice_http: string;
  calling_window: [number, number];
  calling_rules_states?: number;
  max_attempts: number;
  company: string;
  agent: string;
}

export interface Stats {
  calls: number;
  outcomes: Partial<Record<Outcome, number>>;
  resolution_rate: number;
  success_rate: number;
  ttfa_p50_ms: number | null;
  ttfa_p95_ms: number | null;
  violations: number;
  blocked_attempts: number;
  dnc_count: number;
  tasks_queued: number;
}

export interface CampaignSummary {
  id: number;
  name: string;
  kind: CampaignKind;
  status: CampaignStatus;
  created_at: string;
  tasks: number;
  by_status: Partial<Record<TaskStatus, number>>;
  by_outcome: Partial<Record<Outcome, number>>;
  attempts: number;
}

/** Result of the pre-call gate (DNC, retry limit, calling hours, ...). */
export interface GateDecision {
  allowed: boolean;
  rule: GateRule;
  reason: string;
}

export interface QueueTask {
  id: number;
  customer: string;
  /** Already masked by the API, e.g. "(212) 555-01••". */
  phone: string;
  timezone: string;
  /** Customer's local wall-clock time, "HH:MM". */
  local_time: string;
  state: string;
  policy_number: string | null;
  line: string | null;
  claim_number: string | null;
  status: TaskStatus;
  attempts: number;
  outcome: Outcome | null;
  last_attempt_at: string | null;
  blocked_reason: string | null;
  gate: GateDecision;
}

export interface CampaignDetail extends CampaignSummary {
  queue: QueueTask[];
}

export interface SimResult {
  persona: string;
  title: string;
  call_id: number;
  customer: string;
  outcome: Outcome;
  /** Outcomes that count as correct for this persona. */
  expected: Outcome[];
  outcome_correct: boolean;
  task_success: boolean;
  failed_checks: string[];
  /** Each entry is [rule_id, detail]. */
  violations: [string, string][];
  /** Agent response time per turn. */
  agent_latency_ms: number[];
  turns: number;
  gating: boolean;
}

export interface SimulateResponse {
  ran: number;
  results: SimResult[];
}

export interface CallRow {
  id: number;
  task_id: number;
  campaign_id: number;
  campaign_kind: CampaignKind;
  customer: string;
  channel: Channel;
  started_at: string;
  duration_s: number | null;
  state: string;
  outcome: Outcome | null;
  verified: boolean;
  recording_consent: boolean | null;
  has_recording: boolean;
  violations: number;
  ttfa_p50_ms: number | null;
  persona: string | null;
}

export interface Turn {
  idx: number;
  speaker: "agent" | "customer";
  /** PII-redacted by the backend before storage. */
  text: string;
  at: string;
  latency_ms: number | null;
  interrupted: boolean;
}

export interface CallEvent {
  id: number;
  kind: string;
  severity: Severity;
  detail: string;
  at: string;
}

/** Voice calls record every field; simulated (text-only) calls record only persona and LLM timings. */
export interface CallMetrics {
  ttfa_ms?: number[];
  ttfa_p50_ms?: number | null;
  ttfa_p95_ms?: number | null;
  stt_ms?: number[];
  llm_first_sentence_ms?: number[];
  interruptions?: number;
  persona?: string;
}

export interface CallDetail extends CallRow {
  ended_at: string | null;
  outcome_notes: string | null;
  metrics: CallMetrics;
  policy_number: string | null;
  phone: string;
  timezone: string;
  turns: Turn[];
  events: CallEvent[];
  callbacks: { requested_time: string; created_at: string }[];
  follow_ups: { kind: string; channel: string; url: string; status: string }[];
}

export interface ComplianceEvent {
  id: number;
  at: string;
  kind: string;
  severity: Severity;
  detail: string;
  call_id: number | null;
  task_id: number | null;
  customer: string | null;
}

export interface DncEntry {
  phone: string;
  reason: string;
  source: string;
  added_at: string;
}

// ---------------------------------------------------------------------------
// Fetch helpers
// ---------------------------------------------------------------------------

/**
 * Thrown for any failed request. `network` is true when the API could not be
 * reached at all (server down, wrong URL, CORS) - the UI shows a
 * "start the API" hint for those.
 */
export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number | null,
    public readonly network: boolean,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...init?.headers },
      cache: "no-store",
    });
  } catch {
    // fetch() only rejects on network-level failure.
    throw new ApiError(`Cannot reach the CallPilot API at ${API_URL}`, null, true);
  }
  if (!res.ok) {
    // FastAPI errors look like {"detail": "..."}; fall back to status text.
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* body was not JSON */
    }
    throw new ApiError(`${res.status}: ${detail}`, res.status, false);
  }
  return (await res.json()) as T;
}

const post = <T>(path: string, body: unknown) => request<T>(path, { method: "POST", body: JSON.stringify(body) });

/** Builds a query string, skipping undefined/empty values. */
function qs(params: Record<string, string | number | boolean | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

export const api = {
  config: () => request<AppConfig>("/api/config"),
  stats: () => request<Stats>("/api/stats"),

  campaigns: () => request<CampaignSummary[]>("/api/campaigns"),
  createCampaign: (name: string, kind: CampaignKind) => post<CampaignSummary>("/api/campaigns", { name, kind }),
  campaign: (id: number | string, enforceHours: boolean) =>
    request<CampaignDetail>(`/api/campaigns/${id}${qs({ enforce_hours: enforceHours })}`),
  setCampaignStatus: (id: number | string, status: CampaignStatus) =>
    post<unknown>(`/api/campaigns/${id}/status`, { status }),
  nextTask: (id: number | string, enforceHours: boolean) =>
    request<{ task_id: number | null }>(`/api/campaigns/${id}/next-task${qs({ enforce_hours: enforceHours })}`),
  simulate: (id: number | string, opts: { personas?: string[]; limit?: number } = {}) =>
    post<SimulateResponse>(`/api/campaigns/${id}/simulate`, opts),

  calls: (opts: { limit?: number; campaignId?: number } = {}) =>
    request<CallRow[]>(`/api/calls${qs({ limit: opts.limit, campaign_id: opts.campaignId })}`),
  call: (id: number | string) => request<CallDetail>(`/api/calls/${id}`),
  /** Direct URL for an <audio> element; 404s when there is no recording. */
  recordingUrl: (id: number | string) => `${API_URL}/api/calls/${id}/recording`,

  complianceEvents: (opts: { severity?: Severity | ""; kind?: string; limit?: number } = {}) =>
    request<ComplianceEvent[]>(`/api/compliance/events${qs(opts)}`),

  dnc: () => request<DncEntry[]>("/api/dnc"),
  addDnc: (phone: string, reason: string) => post<unknown>("/api/dnc", { phone, reason }),
};
