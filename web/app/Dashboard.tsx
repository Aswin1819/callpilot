"use client";

import { useState, type FormEvent } from "react";
import { api, type CampaignKind } from "@/lib/api";
import { KIND_LABEL, dateTime, ms, pct } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import { BarLegend, CampaignBars } from "@/components/CampaignBars";
import { CallsTable } from "@/components/CallsTable";
import {
  Badge,
  Card,
  EmptyState,
  ErrorNotice,
  PageHeader,
  Spinner,
  Table,
  TextLink,
  buttonVariants,
  input,
  td,
  th,
} from "@/components/ui";

function Kpi({
  label,
  value,
  tone = "neutral",
  hint,
}: {
  label: string;
  value: string | number;
  tone?: "neutral" | "good" | "bad";
  hint?: string;
}) {
  const toneClass = tone === "good" ? "text-success" : tone === "bad" ? "text-danger" : "text-foreground";
  return (
    <div className="rounded-xl border border-border bg-card p-4 shadow-sm" title={hint}>
      <div className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${toneClass}`}>{value}</div>
    </div>
  );
}

export function Dashboard() {
  // Poll stats/campaigns/calls every 5 s so numbers move while calls run in other tabs.
  const stats = useApi(() => api.stats(), [], 5000);
  const config = useApi(() => api.config(), []);
  const campaigns = useApi(() => api.campaigns(), [], 5000);
  const calls = useApi(() => api.calls({ limit: 8 }), [], 5000);

  const [name, setName] = useState("");
  const [kind, setKind] = useState<CampaignKind>("renewal_reminder");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<unknown>();

  async function createCampaign(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setCreating(true);
    setCreateError(undefined);
    try {
      await api.createCampaign(name.trim(), kind);
      setName("");
      campaigns.reload();
    } catch (err) {
      setCreateError(err);
    } finally {
      setCreating(false);
    }
  }

  // If the API is down, every request fails the same way; show one notice.
  if (stats.error && !stats.data) {
    return (
      <>
        <PageHeader title="Campaign dashboard" />
        <ErrorNotice error={stats.error} />
      </>
    );
  }

  const s = stats.data;
  const cfg = config.data;

  return (
    <>
      <PageHeader
        title="Campaign dashboard"
        subtitle={
          cfg ? `${cfg.agent}, AI assistant for ${cfg.company}` : "Outbound follow-up calls for insurance policies"
        }
      />

      {/* Provider badges: which LLM / speech stack the backend is using. */}
      {cfg && (
        <div className="mb-4 flex flex-wrap items-center gap-2 text-sm" aria-label="Active providers">
          <Badge
            className={
              cfg.llm === "fake"
                ? "bg-warning-soft text-warning-soft-foreground ring-warning/30"
                : "bg-primary-soft text-primary-soft-foreground ring-primary/30"
            }
          >
            LLM: {cfg.llm}
            {cfg.llm_model && cfg.llm_model !== cfg.llm ? ` (${cfg.llm_model})` : ""}
          </Badge>
          <Badge>STT: {cfg.stt}</Badge>
          <Badge>TTS: {cfg.tts}</Badge>
          <Badge className="bg-success-soft text-success-soft-foreground ring-success/30">
            Telephony: {cfg.telephony}
            {cfg.telephony === "browser" ? " (stub, no real dialing)" : ""}
          </Badge>
          <Badge>
            Calling window {cfg.calling_window[0]}:00–{cfg.calling_window[1]}:00 callee time + state rules
            {cfg.calling_rules_states ? ` (${cfg.calling_rules_states} states)` : ""}
          </Badge>
          <Badge>Max attempts {cfg.max_attempts}</Badge>
        </div>
      )}

      {!s ? (
        <Spinner />
      ) : (
        <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-8">
          <Kpi label="Calls" value={s.calls} />
          <Kpi
            label="Success rate"
            value={pct(s.success_rate)}
            hint="Calls that reached the right outcome for the task"
          />
          <Kpi label="Resolution" value={pct(s.resolution_rate)} hint="Calls ending in a definite outcome" />
          <Kpi
            label="TTFA p50"
            value={ms(s.ttfa_p50_ms)}
            hint="Time to first agent audio after the customer stops talking"
          />
          <Kpi label="TTFA p95" value={ms(s.ttfa_p95_ms)} />
          <Kpi
            label="Violations"
            value={s.violations}
            tone={s.violations === 0 ? "good" : "bad"}
            hint="Compliance rule violations found by the post-call audit"
          />
          <Kpi
            label="Blocked attempts"
            value={s.blocked_attempts}
            hint="Calls refused by the pre-call gate (DNC, hours, retry limits)"
          />
          <Kpi label="DNC numbers" value={s.dnc_count} />
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3 [&>*]:min-w-0">
        <Card title="Campaigns" className="lg:col-span-2">
          {campaigns.error ? (
            <ErrorNotice error={campaigns.error} />
          ) : !campaigns.data ? (
            <Spinner />
          ) : campaigns.data.length === 0 ? (
            <EmptyState>No campaigns yet.</EmptyState>
          ) : (
            <Table caption="Campaigns">
              <thead>
                <tr>
                  <th className={th}>Name</th>
                  <th className={th}>Kind</th>
                  <th className={th}>Status</th>
                  <th className={th}>Tasks</th>
                  <th className={th}>Progress</th>
                </tr>
              </thead>
              <tbody>
                {campaigns.data.map((c) => (
                  <tr key={c.id} className="hover:bg-muted/50">
                    <td className={td}>
                      <TextLink href={`/campaigns/${c.id}`}>{c.name}</TextLink>
                      <div className="text-xs text-muted-foreground">created {dateTime(c.created_at)}</div>
                    </td>
                    <td className={td}>{KIND_LABEL[c.kind] ?? c.kind}</td>
                    <td className={td}>
                      <Badge
                        className={
                          c.status === "running"
                            ? "bg-success-soft text-success-soft-foreground ring-success/30"
                            : undefined
                        }
                      >
                        {c.status}
                      </Badge>
                    </td>
                    <td className={`${td} tabular-nums`}>
                      {c.tasks}
                      <div className="text-xs text-muted-foreground">{c.attempts} attempts</div>
                    </td>
                    <td className={td}>
                      <CampaignBars c={c} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
          <div className="mt-3">
            <BarLegend />
          </div>
        </Card>

        <Card title="New campaign">
          <form onSubmit={createCampaign} className="space-y-3">
            <div>
              <label htmlFor="cname" className="mb-1 block text-sm font-medium text-foreground">
                Name
              </label>
              <input
                id="cname"
                className={input}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. January renewals"
                required
              />
            </div>
            <div>
              <label htmlFor="ckind" className="mb-1 block text-sm font-medium text-foreground">
                Kind
              </label>
              <select
                id="ckind"
                className={input}
                value={kind}
                onChange={(e) => setKind(e.target.value as CampaignKind)}
              >
                {(Object.keys(KIND_LABEL) as CampaignKind[]).map((k) => (
                  <option key={k} value={k}>
                    {KIND_LABEL[k]}
                  </option>
                ))}
              </select>
            </div>
            {createError !== undefined && <ErrorNotice error={createError} />}
            <button type="submit" className={buttonVariants()} disabled={creating || !name.trim()}>
              {creating ? "Creating…" : "Create campaign"}
            </button>
            <p className="text-xs text-muted-foreground">
              The backend fills the queue with matching customers from the seeded book of policies.
            </p>
          </form>
        </Card>
      </div>

      <Card title="Recent calls" className="mt-6" actions={<TextLink href="/calls">All calls →</TextLink>}>
        {calls.error ? (
          <ErrorNotice error={calls.error} />
        ) : !calls.data ? (
          <Spinner />
        ) : (
          <CallsTable calls={calls.data} compact />
        )}
      </Card>
    </>
  );
}
