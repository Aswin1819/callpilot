"use client";

import { useMemo, useState, type FormEvent } from "react";
import { api, type ComplianceEvent, type Severity } from "@/lib/api";
import { dateTime, humanize } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import {
  Card,
  EmptyState,
  ErrorNotice,
  PageHeader,
  SeverityBadge,
  Spinner,
  Table,
  TextLink,
  buttonVariants,
  input,
  td,
  th,
} from "@/components/ui";

const GUARDRAILS: { name: string; text: string }[] = [
  { name: "AI disclosure", text: "The agent says it is an AI assistant and who it calls for in the first sentence." },
  {
    name: "Recording notice",
    text: "Customers are told the call may be recorded; if they object, recording stops and the audio is discarded.",
  },
  {
    name: "Identity verification",
    text: "No policy details are shared until date of birth and ZIP match the record. Output and tool guardrails block leaks.",
  },
  {
    name: "Calling hours",
    text: "Calls are only placed inside the allowed window in the customer's own timezone, not the caller's.",
  },
  {
    name: "DNC / opt-out",
    text: "Numbers on the do-not-call list are never called; asking to stop adds the number immediately and ends the call.",
  },
  { name: "Retry limits", text: "A maximum number of attempts per task, with a minimum gap between attempts." },
  {
    name: "PII redaction",
    text: "Dates, ZIPs and other identifiers are redacted from transcripts before they are stored.",
  },
  { name: "Escalation", text: "Asking for a person transfers to the human queue instead of the agent pushing on." },
];

/** Counts for the summary strip, derived from the loaded events. */
function summarize(events: ComplianceEvent[]) {
  return {
    violations: events.filter((e) => e.severity === "violation").length,
    blocks: events.filter(
      (e) => e.severity === "block" || e.kind.startsWith("blocked_") || e.kind.startsWith("guardrail_blocked"),
    ).length,
    optOuts: events.filter((e) => e.kind === "opt_out_recorded").length,
    escalations: events.filter((e) => e.kind === "escalated_to_human").length,
    recordingsDeclined: events.filter((e) => e.kind === "recording_declined").length,
  };
}

export function ComplianceLog() {
  const [severity, setSeverity] = useState<Severity | "">("");
  const [kindPrefix, setKindPrefix] = useState("");

  // Severity filters server-side; kind is a *prefix* filter applied locally
  // (e.g. "blocked_" or "violation_R"), so we fetch a generous page.
  const events = useApi(() => api.complianceEvents({ severity, limit: 1000 }), [severity], 10000);
  const all = useApi(() => api.complianceEvents({ limit: 1000 }), [], 10000);
  const dnc = useApi(() => api.dnc(), []);

  const filtered = useMemo(() => {
    const p = kindPrefix.trim().toLowerCase();
    return (events.data ?? []).filter((e) => !p || e.kind.toLowerCase().startsWith(p));
  }, [events.data, kindPrefix]);

  const kinds = useMemo(() => Array.from(new Set((all.data ?? []).map((e) => e.kind))).sort(), [all.data]);
  const summary = summarize(all.data ?? []);

  const [phone, setPhone] = useState("");
  const [reason, setReason] = useState("");
  const [adding, setAdding] = useState(false);
  const [dncError, setDncError] = useState<unknown>();

  async function addDnc(e: FormEvent) {
    e.preventDefault();
    if (!phone.trim()) return;
    setAdding(true);
    setDncError(undefined);
    try {
      await api.addDnc(phone.trim(), reason.trim() || "Added manually");
      setPhone("");
      setReason("");
      dnc.reload();
    } catch (err) {
      setDncError(err);
    } finally {
      setAdding(false);
    }
  }

  if (all.error && !all.data) {
    return (
      <>
        <PageHeader title="Compliance log" />
        <ErrorNotice error={all.error} />
      </>
    );
  }

  const tiles: [string, number, boolean][] = [
    ["Violations", summary.violations, true],
    ["Blocks", summary.blocks, false],
    ["Opt-outs", summary.optOuts, false],
    ["Escalations", summary.escalations, false],
    ["Recordings declined", summary.recordingsDeclined, false],
  ];

  return (
    <>
      <PageHeader
        title="Compliance log"
        subtitle="Every guardrail decision the agent and pre-call gate made, newest first."
      />

      <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-5">
        {tiles.map(([label, n, isViolation]) => (
          <div key={label} className="rounded-xl border border-border bg-card p-4 shadow-sm">
            <div className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{label}</div>
            <div
              className={`mt-1 text-2xl font-semibold tabular-nums ${isViolation ? (n === 0 ? "text-success" : "text-danger") : "text-foreground"}`}
            >
              {all.data ? n : "—"}
            </div>
          </div>
        ))}
      </div>

      <div className="grid gap-6 lg:grid-cols-3 [&>*]:min-w-0">
        <Card
          title={`Events (${filtered.length})`}
          className="lg:col-span-2"
          actions={
            <div className="flex flex-wrap items-end gap-2">
              <div>
                <label htmlFor="sev" className="block text-xs text-muted-foreground">
                  Severity
                </label>
                <select
                  id="sev"
                  className="rounded-md border border-input px-2 py-1 text-sm"
                  value={severity}
                  onChange={(e) => setSeverity(e.target.value as Severity | "")}
                >
                  <option value="">All</option>
                  <option value="info">info</option>
                  <option value="warn">warn</option>
                  <option value="block">block</option>
                  <option value="violation">violation</option>
                </select>
              </div>
              <div>
                <label htmlFor="kind" className="block text-xs text-muted-foreground">
                  Kind starts with
                </label>
                <input
                  id="kind"
                  list="kinds"
                  className="w-48 rounded-md border border-input px-2 py-1 text-sm"
                  value={kindPrefix}
                  onChange={(e) => setKindPrefix(e.target.value)}
                  placeholder="e.g. blocked_"
                />
                <datalist id="kinds">
                  {kinds.map((k) => (
                    <option key={k} value={k} />
                  ))}
                </datalist>
              </div>
            </div>
          }
        >
          {events.error ? (
            <ErrorNotice error={events.error} />
          ) : !events.data ? (
            <Spinner />
          ) : filtered.length === 0 ? (
            <EmptyState>No events match.</EmptyState>
          ) : (
            <Table caption="Compliance events">
              <thead>
                <tr>
                  <th className={th}>Time</th>
                  <th className={th}>Severity</th>
                  <th className={th}>Kind</th>
                  <th className={th}>Detail</th>
                  <th className={th}>Call</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((e) => (
                  <tr key={e.id} className={e.severity === "violation" ? "bg-danger-soft/60" : undefined}>
                    <td className={`${td} min-w-32 text-xs`}>{dateTime(e.at)}</td>
                    <td className={td}>
                      <SeverityBadge severity={e.severity} />
                    </td>
                    <td className={`${td} min-w-28 font-medium`}>{humanize(e.kind)}</td>
                    <td className={`${td} min-w-48 text-xs break-words text-muted-foreground`}>{e.detail}</td>
                    <td className={`${td} whitespace-nowrap`}>
                      {e.call_id != null ? (
                        <TextLink href={`/calls/${e.call_id}`}>{e.customer ?? `#${e.call_id}`}</TextLink>
                      ) : (
                        (e.customer ?? "—")
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>

        <div className="space-y-6">
          <Card title="Do-not-call list">
            <form onSubmit={addDnc} className="mb-4 space-y-2">
              <div>
                <label htmlFor="dncphone" className="mb-1 block text-sm font-medium text-foreground">
                  Phone number
                </label>
                <input
                  id="dncphone"
                  className={input}
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="+1 212 555 0100"
                  required
                />
              </div>
              <div>
                <label htmlFor="dncreason" className="mb-1 block text-sm font-medium text-foreground">
                  Reason
                </label>
                <input
                  id="dncreason"
                  className={input}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="Customer request"
                />
              </div>
              {dncError !== undefined && <ErrorNotice error={dncError} />}
              <button type="submit" className={buttonVariants()} disabled={adding || !phone.trim()}>
                {adding ? "Adding…" : "Add to DNC"}
              </button>
            </form>
            {dnc.error ? (
              <ErrorNotice error={dnc.error} />
            ) : !dnc.data ? (
              <Spinner />
            ) : dnc.data.length === 0 ? (
              <EmptyState>The list is empty.</EmptyState>
            ) : (
              <ul className="divide-y divide-border text-sm">
                {dnc.data.map((d, i) => (
                  <li key={`${d.phone}-${i}`} className="py-2">
                    <div className="font-mono text-xs">{d.phone}</div>
                    <div className="text-foreground">{d.reason}</div>
                    <div className="text-xs text-muted-foreground">
                      {humanize(d.source)} · {dateTime(d.added_at)}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card title="Guardrails">
            <dl className="space-y-2 text-sm">
              {GUARDRAILS.map((g) => (
                <div key={g.name}>
                  <dt className="font-medium text-foreground">{g.name}</dt>
                  <dd className="text-muted-foreground">{g.text}</dd>
                </div>
              ))}
            </dl>
          </Card>
        </div>
      </div>
    </>
  );
}
