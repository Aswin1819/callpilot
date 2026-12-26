/**
 * Display helpers: labels and colour classes for enums, plus number/date formatting.
 * Colour choices keep text at >= 4.5:1 contrast on their tinted backgrounds.
 */
import type { CampaignKind, Outcome, Severity, TaskStatus } from "./api";

export const KIND_LABEL: Record<CampaignKind, string> = {
  renewal_reminder: "Renewal reminder",
  missing_documents: "Missing documents",
  premium_due: "Premium due",
};

export const OUTCOME_LABEL: Record<Outcome, string> = {
  renewed: "Resolved",
  declined: "Declined",
  callback_scheduled: "Callback scheduled",
  wants_human: "Wants a human",
  wrong_person: "Wrong person",
  do_not_call: "Do not call",
  voicemail: "Voicemail",
  no_outcome: "No outcome",
};

/** Longer explanation, used as a tooltip. "renewed" covers renew / pay / upload. */
export const OUTCOME_HELP: Record<Outcome, string> = {
  renewed: "Resolved: renewed, agreed to pay, or will upload documents",
  declined: "Verified customer said no; not called again in this campaign",
  callback_scheduled: "Customer asked to be called back later",
  wants_human: "Escalated to a human agent",
  wrong_person: "Reached someone other than the policyholder",
  do_not_call: "Customer opted out; number added to DNC",
  voicemail: "Reached voicemail; nothing left on the machine, retried later",
  no_outcome: "Call dropped, went silent or failed; retried later",
};

export const OUTCOME_CLASS: Record<Outcome, string> = {
  renewed: "bg-success-soft text-success-soft-foreground ring-success/30",
  declined: "bg-primary-soft text-primary-soft-foreground ring-primary/30",
  callback_scheduled: "bg-info-soft text-info-soft-foreground ring-info/30",
  wants_human:
    "bg-violet-100 dark:bg-violet-950 text-violet-800 dark:text-violet-300 ring-violet-300 dark:ring-violet-800",
  wrong_person: "bg-warning-soft text-warning-soft-foreground ring-warning/30",
  do_not_call: "bg-danger-soft text-danger-soft-foreground ring-danger/30",
  voicemail: "bg-muted text-muted-foreground ring-border",
  no_outcome: "bg-muted text-foreground ring-border",
};

/** Solid colours for stacked progress bars. */
export const OUTCOME_BAR: Record<Outcome, string> = {
  renewed: "bg-success",
  declined: "bg-primary",
  callback_scheduled: "bg-info",
  wants_human: "bg-violet-500",
  wrong_person: "bg-warning",
  do_not_call: "bg-danger",
  voicemail: "bg-muted-foreground",
  no_outcome: "bg-subtle-foreground",
};

export const STATUS_LABEL: Record<TaskStatus, string> = {
  queued: "Queued",
  in_progress: "In progress",
  completed: "Completed",
  blocked: "Blocked",
  exhausted: "Exhausted",
  callback_due: "Callback due",
};

export const STATUS_CLASS: Record<TaskStatus, string> = {
  queued: "bg-muted text-foreground ring-border",
  in_progress: "bg-info-soft text-info-soft-foreground ring-info/30",
  completed: "bg-success-soft text-success-soft-foreground ring-success/30",
  blocked: "bg-danger-soft text-danger-soft-foreground ring-danger/30",
  exhausted: "bg-warning-soft text-warning-soft-foreground ring-warning/30",
  callback_due:
    "bg-violet-100 dark:bg-violet-950 text-violet-800 dark:text-violet-300 ring-violet-300 dark:ring-violet-800",
};

export const STATUS_BAR: Record<TaskStatus, string> = {
  queued: "bg-input",
  in_progress: "bg-info",
  completed: "bg-success",
  blocked: "bg-danger",
  exhausted: "bg-warning",
  callback_due: "bg-violet-500",
};

export const SEVERITY_CLASS: Record<Severity, string> = {
  info: "bg-muted text-foreground ring-border",
  warn: "bg-warning-soft text-warning-soft-foreground ring-warning/30",
  block: "bg-warning-soft text-warning-soft-foreground ring-warning/30",
  violation: "bg-danger-soft text-danger-soft-foreground ring-danger/30",
};

/** Left border colour for timeline items. */
export const SEVERITY_BORDER: Record<Severity, string> = {
  info: "border-input",
  warn: "border-warning",
  block: "border-warning",
  violation: "border-danger",
};

export function pct(x: number | null | undefined): string {
  return x == null ? "—" : `${Math.round(x * 100)}%`;
}

export function ms(x: number | null | undefined): string {
  if (x == null) return "—";
  return x >= 1000 ? `${(x / 1000).toFixed(2)} s` : `${Math.round(x)} ms`;
}

export function duration(s: number | null | undefined): string {
  if (s == null) return "—";
  const m = Math.floor(s / 60);
  const sec = Math.round(s % 60);
  return m ? `${m}m ${sec}s` : `${sec}s`;
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function time(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** "precall_checks_passed" -> "Precall checks passed". */
export function humanize(s: string): string {
  const t = s.replace(/_/g, " ").replace(/\b(ai|dnc|pii|sms|stt|tts|llm)\b/gi, (w) => w.toUpperCase());
  return t.charAt(0).toUpperCase() + t.slice(1);
}
