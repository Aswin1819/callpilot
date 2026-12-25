import type { CallRow } from "@/lib/api";
import { KIND_LABEL, dateTime, duration, ms } from "@/lib/format";
import { Badge, EmptyState, OutcomeBadge, Table, TextLink, td, th } from "./ui";

/** Table of calls, used on the dashboard (compact) and /calls (full). */
export function CallsTable({ calls, compact = false }: { calls: CallRow[]; compact?: boolean }) {
  if (calls.length === 0) return <EmptyState>No calls yet. Start one from a campaign&apos;s queue.</EmptyState>;
  return (
    <Table caption="Calls">
      <thead>
        <tr>
          <th className={th}>Customer</th>
          {!compact && <th className={th}>Campaign</th>}
          <th className={th}>Channel</th>
          <th className={th}>Started</th>
          {!compact && <th className={th}>Duration</th>}
          <th className={th}>Outcome</th>
          {!compact && <th className={th}>Verified</th>}
          {!compact && <th className={th}>TTFA p50</th>}
          <th className={th}>Violations</th>
        </tr>
      </thead>
      <tbody>
        {calls.map((c) => (
          <tr key={c.id} className="hover:bg-muted/50">
            <td className={td}>
              <TextLink href={`/calls/${c.id}`}>{c.customer}</TextLink>
              {c.persona && <div className="text-xs text-muted-foreground">persona: {c.persona}</div>}
            </td>
            {!compact && <td className={td}>{KIND_LABEL[c.campaign_kind] ?? c.campaign_kind}</td>}
            <td className={td}>
              <Badge>{c.channel}</Badge>
            </td>
            <td className={`${td} whitespace-nowrap`}>{dateTime(c.started_at)}</td>
            {!compact && <td className={td}>{duration(c.duration_s)}</td>}
            <td className={td}>
              <OutcomeBadge outcome={c.outcome} />
            </td>
            {!compact && <td className={td}>{c.verified ? "Yes" : "No"}</td>}
            {!compact && <td className={td}>{ms(c.ttfa_p50_ms)}</td>}
            <td className={`${td} ${c.violations ? "font-semibold text-danger" : "text-success"}`}>{c.violations}</td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}
