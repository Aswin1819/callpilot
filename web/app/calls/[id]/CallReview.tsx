"use client";

import { useParams } from "next/navigation";
import { api } from "@/lib/api";
import { KIND_LABEL, SEVERITY_BORDER, dateTime, duration, humanize, ms, time } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import {
  Badge,
  Card,
  EmptyState,
  ErrorNotice,
  OutcomeBadge,
  PageHeader,
  SeverityBadge,
  Spinner,
  TextLink,
  VerifiedBadge,
} from "@/components/ui";

/** Small horizontal bars, one per turn, scaled to the slowest value. */
function TurnBars({ values, label }: { values: number[]; label: string }) {
  if (values.length === 0) return <p className="text-sm text-muted-foreground">No {label} samples.</p>;
  const max = Math.max(...values, 1);
  return (
    <ol className="space-y-1" aria-label={label}>
      {values.map((v, i) => (
        <li key={i} className="flex items-center gap-2 text-xs">
          <span className="w-12 text-muted-foreground">Turn {i + 1}</span>
          <div className="h-2 flex-1 rounded-full bg-muted">
            <div className="h-full rounded-full bg-primary" style={{ width: `${(v / max) * 100}%` }} />
          </div>
          <span className="w-16 text-right text-foreground tabular-nums">{ms(v)}</span>
        </li>
      ))}
    </ol>
  );
}

function Stat({ label, value }: { label: string; value: string | number }) {
  return (
    <div>
      <div className="text-xs tracking-wide text-muted-foreground uppercase">{label}</div>
      <div className="text-lg font-semibold text-foreground tabular-nums">{value}</div>
    </div>
  );
}

export function CallReview() {
  const { id } = useParams<{ id: string }>();
  const call = useApi(() => api.call(id), [id]);

  if (call.error && !call.data) return <ErrorNotice error={call.error} />;
  if (!call.data) return <Spinner />;
  const c = call.data;
  const persona = c.persona ?? c.metrics.persona;
  const avg = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);

  return (
    <>
      <nav aria-label="Breadcrumb" className="mb-2 text-sm">
        <TextLink href="/calls">← All calls</TextLink>
      </nav>
      <PageHeader
        title={`${c.customer}`}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <span>{KIND_LABEL[c.campaign_kind] ?? c.campaign_kind}</span>·<span>{dateTime(c.started_at)}</span>·
            <span>{duration(c.duration_s)}</span>
            <Badge>{c.channel}</Badge>
            <OutcomeBadge outcome={c.outcome} />
            <VerifiedBadge verified={c.verified} />
            {persona && (
              <Badge className="bg-violet-100 text-violet-800 ring-violet-300 dark:bg-violet-950 dark:text-violet-300 dark:ring-violet-800">
                persona: {persona}
              </Badge>
            )}
            {c.violations > 0 ? (
              <Badge className="bg-danger-soft text-danger-soft-foreground ring-danger/30">
                {c.violations} violations
              </Badge>
            ) : (
              <Badge className="bg-success-soft text-success-soft-foreground ring-success/30">0 violations</Badge>
            )}
          </span>
        }
      />
      <p className="-mt-4 mb-6 text-xs text-muted-foreground">
        Call #{c.id} · task #{c.task_id} · policy {c.policy_number ?? "—"} · {c.phone} · {c.timezone}
      </p>

      <div className="grid gap-6 lg:grid-cols-3 [&>*]:min-w-0">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Recording">
            {c.has_recording ? (
              <>
                {/* Stereo WAV: left channel = customer, right channel = agent. */}
                <audio controls preload="metadata" src={api.recordingUrl(c.id)} className="w-full">
                  Your browser cannot play this recording.
                </audio>
                <p className="mt-2 text-xs text-muted-foreground">
                  Stereo: customer on the left channel, agent on the right.
                </p>
              </>
            ) : (
              <p className="text-sm text-muted-foreground">No recording: customer declined or text-only call.</p>
            )}
          </Card>

          <Card title="Transcript (PII redacted)">
            {c.turns.length === 0 ? (
              <EmptyState>No turns recorded.</EmptyState>
            ) : (
              <ol className="space-y-3">
                {c.turns.map((t) => (
                  <li key={t.idx} className={`flex ${t.speaker === "customer" ? "justify-end" : "justify-start"}`}>
                    <div
                      className={`max-w-[80%] rounded-2xl px-3 py-2 text-sm ${
                        t.speaker === "agent"
                          ? "rounded-bl-sm bg-muted text-foreground"
                          : "rounded-br-sm bg-primary text-primary-foreground"
                      }`}
                    >
                      <div
                        className={`mb-0.5 flex flex-wrap gap-2 text-[11px] font-semibold tracking-wide uppercase ${t.speaker === "agent" ? "text-muted-foreground" : "text-primary-foreground/80"}`}
                      >
                        <span>{t.speaker}</span>
                        <span className="font-normal normal-case">{time(t.at)}</span>
                        {t.latency_ms != null && (
                          <span className="font-normal normal-case">reply {ms(t.latency_ms)}</span>
                        )}
                        {t.interrupted && (
                          <span className="rounded bg-warning-soft px-1 text-warning-soft-foreground normal-case">
                            interrupted
                          </span>
                        )}
                      </div>
                      {t.text}
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </Card>
        </div>

        <div className="space-y-4">
          <Card title="Latency">
            <div className="mb-4 grid grid-cols-3 gap-2">
              <Stat label="TTFA p50" value={ms(c.metrics.ttfa_p50_ms)} />
              <Stat label="TTFA p95" value={ms(c.metrics.ttfa_p95_ms)} />
              <Stat label="Barge-ins" value={c.metrics.interruptions ?? "—"} />
            </div>
            <h3 className="mb-1 text-xs font-semibold text-foreground">Time to first agent audio, per turn</h3>
            <TurnBars values={c.metrics.ttfa_ms ?? []} label="TTFA" />
            <div className="mt-4 grid grid-cols-2 gap-2 text-sm text-foreground">
              <div>
                STT avg: <strong>{ms(avg(c.metrics.stt_ms ?? []))}</strong>
              </div>
              <div>
                LLM 1st sentence avg: <strong>{ms(avg(c.metrics.llm_first_sentence_ms ?? []))}</strong>
              </div>
            </div>
          </Card>

          <Card title="Outcome">
            <OutcomeBadge outcome={c.outcome} />
            <p className="mt-2 text-sm text-foreground">{c.outcome_notes || "No notes."}</p>
            {c.callbacks.length > 0 && (
              <div className="mt-3">
                <h3 className="text-xs font-semibold text-foreground">Callbacks</h3>
                <ul className="mt-1 text-sm text-foreground">
                  {c.callbacks.map((cb, i) => (
                    <li key={i}>
                      Requested: <strong>{cb.requested_time}</strong>{" "}
                      <span className="text-xs text-muted-foreground">(logged {dateTime(cb.created_at)})</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {c.follow_ups.length > 0 && (
              <div className="mt-3">
                <h3 className="text-xs font-semibold text-foreground">Follow-up links</h3>
                <ul className="mt-1 space-y-1 text-sm">
                  {c.follow_ups.map((f, i) => (
                    <li key={i} className="rounded-lg bg-muted/60 p-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <strong>{humanize(f.kind)}</strong> via {f.channel}
                        <Badge className="bg-warning-soft text-warning-soft-foreground ring-warning/30">
                          {f.status} · stubbed, not sent
                        </Badge>
                      </div>
                      <code className="text-xs break-all text-muted-foreground">{f.url}</code>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Card>

          <Card title="Compliance timeline">
            {c.events.length === 0 ? (
              <EmptyState>No events.</EmptyState>
            ) : (
              <ol className="space-y-2">
                {c.events.map((e) => (
                  <li key={e.id} className={`border-l-4 pl-3 ${SEVERITY_BORDER[e.severity]}`}>
                    <div className="flex flex-wrap items-center gap-2 text-sm font-medium text-foreground">
                      {humanize(e.kind)} <SeverityBadge severity={e.severity} />
                      <span className="text-xs font-normal text-muted-foreground">{time(e.at)}</span>
                    </div>
                    <p className="text-xs text-muted-foreground">{e.detail}</p>
                  </li>
                ))}
              </ol>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
