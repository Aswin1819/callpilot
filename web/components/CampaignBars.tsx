import type { CampaignSummary, Outcome, TaskStatus } from "@/lib/api";
import { OUTCOME_BAR, OUTCOME_LABEL, STATUS_BAR, STATUS_LABEL } from "@/lib/format";
import { StackedBar } from "./ui";

/** Two stacked bars for a campaign: task status mix, then outcomes so far. */
export function CampaignBars({ c }: { c: CampaignSummary }) {
  const statusSegs = (Object.keys(STATUS_BAR) as TaskStatus[]).map((k) => ({
    key: k,
    value: c.by_status[k] ?? 0,
    className: STATUS_BAR[k],
    label: STATUS_LABEL[k],
  }));
  const outcomeSegs = (Object.keys(OUTCOME_BAR) as Outcome[]).map((k) => ({
    key: k,
    value: c.by_outcome[k] ?? 0,
    className: OUTCOME_BAR[k],
    label: OUTCOME_LABEL[k],
  }));
  const outcomeTotal = outcomeSegs.reduce((a, s) => a + s.value, 0);
  const done = c.tasks - (c.by_status.queued ?? 0);

  return (
    <div className="min-w-48 space-y-1.5">
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>Status</span>
        <span>
          {done}/{c.tasks} touched
        </span>
      </div>
      <StackedBar segments={statusSegs} total={c.tasks} label="Task status" />
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>Outcomes</span>
        <span>{outcomeTotal}</span>
      </div>
      <StackedBar segments={outcomeSegs} total={c.tasks} label="Outcomes" />
    </div>
  );
}

/** Colour key for the bars above. */
export function BarLegend() {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
      {(Object.keys(STATUS_BAR) as TaskStatus[]).map((k) => (
        <span key={k} className="inline-flex items-center gap-1">
          <span className={`h-2 w-2 rounded-full ${STATUS_BAR[k]}`} aria-hidden />
          {STATUS_LABEL[k]}
        </span>
      ))}
      <span aria-hidden className="text-subtle-foreground">
        |
      </span>
      {(Object.keys(OUTCOME_BAR) as Outcome[]).map((k) => (
        <span key={k} className="inline-flex items-center gap-1">
          <span className={`h-2 w-2 rounded-full ${OUTCOME_BAR[k]}`} aria-hidden />
          {OUTCOME_LABEL[k]}
        </span>
      ))}
    </div>
  );
}
