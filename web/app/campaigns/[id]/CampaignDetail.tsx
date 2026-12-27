"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, type CampaignStatus, type SimulateResponse } from "@/lib/api";
import { KIND_LABEL, OUTCOME_LABEL, humanize, ms } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import { BarLegend, CampaignBars } from "@/components/CampaignBars";
import {
  Badge,
  Card,
  EmptyState,
  ErrorNotice,
  OutcomeBadge,
  PageHeader,
  Spinner,
  StatusBadge,
  Table,
  TextLink,
  buttonVariants,
  td,
  th,
} from "@/components/ui";
import { CheckIcon, PauseIcon, PhoneIcon, PlayIcon, StatusDot, XIcon } from "@/components/icons";

export function CampaignDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();

  // Calling-hours enforcement is on by default. Turning it off is only
  // acceptable here because every call is a local browser/simulated test call.
  const [enforceHours, setEnforceHours] = useState(true);

  const campaign = useApi(() => api.campaign(id, enforceHours), [id, enforceHours], 5000);
  const config = useApi(() => api.config(), []);
  const maxAttempts = config.data?.max_attempts ?? 3;

  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<unknown>();
  const [notice, setNotice] = useState<string | null>(null);
  const [sim, setSim] = useState<SimulateResponse | null>(null);
  const [simLimit, setSimLimit] = useState(5);

  async function run<T>(label: string, fn: () => Promise<T>): Promise<T | undefined> {
    setBusy(label);
    setActionError(undefined);
    setNotice(null);
    try {
      return await fn();
    } catch (e) {
      setActionError(e);
      return undefined;
    } finally {
      setBusy(null);
    }
  }

  const setStatus = (status: CampaignStatus) =>
    run(status, async () => {
      await api.setCampaignStatus(id, status);
      campaign.reload();
    });

  const callNext = () =>
    run("next", async () => {
      const { task_id } = await api.nextTask(id, enforceHours);
      if (task_id == null) {
        setNotice(
          enforceHours
            ? "No task is callable right now (all finished, blocked, or outside calling hours). Try turning off calling-hours enforcement for a local test."
            : "No callable task left in this campaign.",
        );
        return;
      }
      router.push(`/call/${task_id}?enforce_hours=${enforceHours}`);
    });

  const simulate = () =>
    run("simulate", async () => {
      setSim(null);
      const res = await api.simulate(id, { limit: simLimit });
      setSim(res);
      campaign.reload();
    });

  if (campaign.error && !campaign.data) return <ErrorNotice error={campaign.error} />;
  if (!campaign.data) return <Spinner />;
  const c = campaign.data;
  const callable = c.queue.filter((t) => t.gate.allowed).length;

  return (
    <>
      <nav aria-label="Breadcrumb" className="mb-2 text-sm">
        <TextLink href="/">← Dashboard</TextLink>
      </nav>
      <PageHeader
        title={c.name}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            {KIND_LABEL[c.kind]} · {c.tasks} tasks · {c.attempts} attempts ·
            <Badge
              className={
                c.status === "running" ? "bg-success-soft text-success-soft-foreground ring-success/30" : undefined
              }
            >
              {c.status}
            </Badge>
          </span>
        }
        actions={
          <>
            {c.status === "running" ? (
              <button
                className={buttonVariants({ variant: "secondary" })}
                onClick={() => setStatus("paused")}
                disabled={!!busy}
              >
                <PauseIcon /> Pause
              </button>
            ) : (
              <button
                className={buttonVariants({ variant: "secondary" })}
                onClick={() => setStatus("running")}
                disabled={!!busy || c.status === "done"}
              >
                <PlayIcon /> Run
              </button>
            )}
            <button
              className={buttonVariants({ variant: "secondary" })}
              onClick={() => setStatus("done")}
              disabled={!!busy || c.status === "done"}
            >
              Mark done
            </button>
          </>
        }
      />

      {actionError !== undefined && (
        <div className="mb-4">
          <ErrorNotice error={actionError} />
        </div>
      )}
      {notice && (
        <div
          role="status"
          className="mb-4 rounded-xl border border-info/40 bg-info-soft p-3 text-sm text-info-soft-foreground"
        >
          {notice}
        </div>
      )}

      <div className="mb-6 grid gap-6 lg:grid-cols-3 [&>*]:min-w-0">
        <Card title="Progress" className="lg:col-span-2">
          <CampaignBars c={c} />
          <div className="mt-3">
            <BarLegend />
          </div>
        </Card>

        <Card title="Calling-hours gate">
          <label className="flex cursor-pointer items-start gap-3">
            <input
              type="checkbox"
              className="mt-0.5 h-4 w-4 accent-primary"
              checked={enforceHours}
              onChange={(e) => setEnforceHours(e.target.checked)}
            />
            <span className="text-sm">
              <span className="font-medium text-foreground">Enforce calling hours</span>
              <span className="block text-muted-foreground">
                Only call between{" "}
                {config.data
                  ? `${config.data.calling_window[0]}:00 and ${config.data.calling_window[1]}:00`
                  : "the allowed window"}{" "}
                in each customer&apos;s own timezone, narrowed further by their state&apos;s rules (Sundays, holidays,
                shorter hours).
              </span>
            </span>
          </label>
          {!enforceHours && (
            <p className="mt-3 rounded-lg bg-warning-soft p-2 text-xs text-warning-soft-foreground">
              Off is allowed only because these are local test calls (browser or simulated) — never real dials. DNC,
              retry limits and every other guardrail still apply, and the skip is written to the compliance log.
            </p>
          )}
        </Card>
      </div>

      <Card
        title={`Call queue (${callable} callable now)`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <button className={buttonVariants()} onClick={callNext} disabled={!!busy}>
              <PhoneIcon />
              {busy === "next" ? "Finding…" : "Call next eligible"}
            </button>
          </div>
        }
      >
        {c.queue.length === 0 ? (
          <EmptyState>This campaign has no tasks.</EmptyState>
        ) : (
          <Table caption="Call queue">
            <thead>
              <tr>
                <th className={th}>Customer</th>
                <th className={th}>Phone</th>
                <th className={th}>Local time</th>
                <th className={th}>Attempts</th>
                <th className={th}>Status</th>
                <th className={th}>Outcome</th>
                <th className={th}>Gate</th>
                <th className={th}>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {c.queue.map((t) => (
                <tr key={t.id} className="hover:bg-muted/50">
                  <td className={td}>
                    <div className="font-medium">{t.customer}</div>
                    <div className="text-xs text-muted-foreground">
                      {[t.policy_number, t.line, t.claim_number && `claim ${t.claim_number}`]
                        .filter(Boolean)
                        .join(" · ")}
                    </div>
                  </td>
                  <td className={`${td} font-mono text-xs whitespace-nowrap`}>{t.phone}</td>
                  <td className={`${td} whitespace-nowrap`}>
                    <span className="tabular-nums">{t.local_time}</span>
                    <div className="text-xs text-muted-foreground">
                      {t.timezone} ({t.state})
                    </div>
                  </td>
                  <td className={`${td} tabular-nums`}>
                    {t.attempts}/{maxAttempts}
                  </td>
                  <td className={td}>
                    <StatusBadge status={t.status} />
                  </td>
                  <td className={td}>
                    <OutcomeBadge outcome={t.outcome} />
                  </td>
                  <td className={`${td} max-w-72`}>
                    {t.gate.allowed ? (
                      <Badge className="bg-success-soft text-success-soft-foreground ring-success/30">
                        <StatusDot /> Callable now
                      </Badge>
                    ) : (
                      <div>
                        <Badge className="bg-danger-soft text-danger-soft-foreground ring-danger/30">
                          {humanize(t.gate.rule)}
                        </Badge>
                        <div className="mt-1 text-xs text-muted-foreground">{t.gate.reason}</div>
                      </div>
                    )}
                  </td>
                  <td className={td}>
                    {t.gate.allowed ? (
                      <Link
                        href={`/call/${t.id}?enforce_hours=${enforceHours}`}
                        className={buttonVariants({ variant: "secondary", size: "sm" })}
                      >
                        Call in browser
                      </Link>
                    ) : (
                      <button
                        className={buttonVariants({ variant: "secondary", size: "sm" })}
                        disabled
                        title={t.gate.reason}
                      >
                        Call in browser
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>

      <Card
        title="Simulated callees"
        className="mt-6"
        actions={
          <div className="flex items-center gap-2">
            <label htmlFor="simlimit" className="text-sm text-muted-foreground">
              Personas
            </label>
            <input
              id="simlimit"
              type="number"
              min={1}
              max={20}
              value={simLimit}
              onChange={(e) => setSimLimit(Math.max(1, Math.min(20, Number(e.target.value) || 1)))}
              className="w-16 rounded-md border border-input bg-card px-2 py-1 text-sm text-foreground"
            />
            <button className={buttonVariants()} onClick={simulate} disabled={!!busy}>
              {busy === "simulate" ? "Running…" : "Run simulated callees"}
            </button>
          </div>
        }
      >
        <p className="mb-3 text-sm text-muted-foreground">
          Runs scripted (or LLM-played) customer personas against the agent over text — never a real call. Each run is a
          full call with gating, verification, guardrails and audit, and appears in the call list.
        </p>
        <p className="mb-3 text-sm text-muted-foreground">
          <strong className="text-foreground">It changes this campaign&apos;s records</strong>, like a real call would:
          it uses attempts, closes tasks, and the opt-out persona adds its (fictional) number to the do-not-call list.
          Re-seed the database to start fresh.
        </p>
        {busy === "simulate" && <Spinner label="Running simulated calls…" />}
        {sim && (
          <>
            <p className="mb-2 text-sm text-foreground">
              Ran {sim.ran} simulated call{sim.ran === 1 ? "" : "s"}; {sim.results.filter((r) => r.task_success).length}{" "}
              succeeded.
            </p>
            <Table caption="Simulation results">
              <thead>
                <tr>
                  <th className={th}>Persona</th>
                  <th className={th}>Customer</th>
                  <th className={th}>Outcome</th>
                  <th className={th}>Expected</th>
                  <th className={th}>Success</th>
                  <th className={th}>Violations</th>
                  <th className={th}>Agent latency</th>
                  <th className={th}>
                    <span className="sr-only">Review</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {sim.results.map((r) => {
                  const lat = r.agent_latency_ms.length ? Math.max(...r.agent_latency_ms) : null;
                  return (
                    <tr key={r.call_id}>
                      <td className={td}>
                        <div className="font-medium">{r.title}</div>
                        <div className="text-xs text-muted-foreground">{r.persona}</div>
                      </td>
                      <td className={td}>{r.customer}</td>
                      <td className={td}>
                        <OutcomeBadge outcome={r.outcome} />
                      </td>
                      <td className={`${td} text-xs`}>{r.expected.map((e) => OUTCOME_LABEL[e] ?? e).join(" or ")}</td>
                      <td className={td}>
                        {r.task_success ? (
                          <Badge className="bg-success-soft text-success-soft-foreground ring-success/30">
                            <CheckIcon className="size-3" /> Pass
                          </Badge>
                        ) : (
                          <div>
                            <Badge className="bg-danger-soft text-danger-soft-foreground ring-danger/30">
                              <XIcon className="size-3" /> Fail
                            </Badge>
                            {r.failed_checks.length > 0 && (
                              <div className="mt-1 text-xs text-danger-soft-foreground">
                                {r.failed_checks.join(", ")}
                              </div>
                            )}
                          </div>
                        )}
                      </td>
                      <td className={td}>
                        {r.violations.length === 0 ? (
                          <span className="text-success">0</span>
                        ) : (
                          <ul className="text-xs text-danger-soft-foreground">
                            {r.violations.map(([rule, detail], i) => (
                              <li key={i}>
                                <strong>{rule}</strong> {detail}
                              </li>
                            ))}
                          </ul>
                        )}
                      </td>
                      <td className={`${td} text-xs`} title="Slowest agent turn">
                        max {ms(lat)}
                      </td>
                      <td className={td}>
                        <TextLink href={`/calls/${r.call_id}`}>Review</TextLink>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
          </>
        )}
      </Card>
    </>
  );
}
