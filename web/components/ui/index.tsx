/**
 * Small presentational building blocks shared by every page.
 * No state, no data fetching - just consistent styling.
 */
import Link from "next/link";
import type { ReactNode } from "react";
import { ApiError, type Outcome, type Severity, type TaskStatus } from "@/lib/api";
import { API_URL } from "@/lib/config";
import {
  OUTCOME_CLASS,
  OUTCOME_HELP,
  OUTCOME_LABEL,
  SEVERITY_CLASS,
  STATUS_CLASS,
  STATUS_LABEL,
  humanize,
} from "@/lib/format";
import { cn } from "@/lib/utils";

import { CheckIcon } from "../icons";
import { buttonVariants } from "./button";

export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-foreground sm:text-3xl">{title}</h1>
        {subtitle && <div className="mt-2 text-sm text-muted-foreground">{subtitle}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Card({
  title,
  actions,
  children,
  className = "",
}: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`rounded-lg border border-border bg-card text-card-foreground shadow-sm ${className}`}>
      {(title || actions) && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3 sm:px-6">
          {title && <h2 className="text-sm font-semibold text-foreground">{title}</h2>}
          {actions}
        </div>
      )}
      <div className="p-4 sm:p-6">{children}</div>
    </section>
  );
}

const BADGE =
  "inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset";

export function Badge({
  className = "bg-muted text-muted-foreground ring-border",
  children,
  title,
}: {
  className?: string;
  children: ReactNode;
  title?: string;
}) {
  return (
    <span className={`${BADGE} ${className}`} title={title}>
      {children}
    </span>
  );
}

export function OutcomeBadge({ outcome }: { outcome: Outcome | string | null | undefined }) {
  if (!outcome) return <span className="text-xs text-muted-foreground">—</span>;
  const o = outcome as Outcome;
  return (
    <Badge className={OUTCOME_CLASS[o] ?? undefined} title={OUTCOME_HELP[o]}>
      {OUTCOME_LABEL[o] ?? humanize(outcome)}
    </Badge>
  );
}

export function StatusBadge({ status }: { status: TaskStatus }) {
  return <Badge className={STATUS_CLASS[status]}>{STATUS_LABEL[status] ?? humanize(status)}</Badge>;
}

export function SeverityBadge({ severity }: { severity: Severity }) {
  return <Badge className={SEVERITY_CLASS[severity]}>{severity}</Badge>;
}

export function VerifiedBadge({ verified }: { verified: boolean }) {
  return verified ? (
    <Badge className="bg-success-soft text-success-soft-foreground ring-success/30">
      <CheckIcon className="size-3" /> Identity verified
    </Badge>
  ) : (
    <Badge>Not verified</Badge>
  );
}

/** Horizontal stacked bar: segments sized by count. */
export function StackedBar({
  segments,
  total,
  label,
}: {
  segments: { key: string; value: number; className: string; label: string }[];
  total: number;
  label: string;
}) {
  return (
    <div
      className="flex h-2.5 w-full overflow-hidden rounded-full bg-muted"
      role="img"
      aria-label={`${label}: ${segments.map((s) => `${s.label} ${s.value}`).join(", ") || "none"}`}
    >
      {total > 0 &&
        segments
          .filter((s) => s.value > 0)
          .map((s) => (
            <div
              key={s.key}
              className={s.className}
              style={{ width: `${(s.value / total) * 100}%` }}
              title={`${s.label}: ${s.value}`}
            />
          ))}
    </div>
  );
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground" role="status">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-input border-t-primary" aria-hidden />
      {label}
    </div>
  );
}

/** Placeholder rows shown while a list loads, so the layout does not jump. */
export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-3 py-2" role="status" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="h-4 animate-pulse rounded bg-muted" style={{ width: `${90 - i * 12}%` }} />
      ))}
    </div>
  );
}

/**
 * Error display. A network failure means the API isn't running, so we show
 * how to fix it rather than a raw stack.
 */
export function ErrorNotice({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const network = error instanceof ApiError ? error.network : error instanceof TypeError;
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState
        title="Not found"
        action={
          <Link href="/" className={buttonVariants({ variant: "secondary" })}>
            Back to the dashboard
          </Link>
        }
      >
        This record doesn&apos;t exist. It may have been removed when the demo data was re-seeded.
      </EmptyState>
    );
  }
  return (
    <div
      role="alert"
      className={`rounded-lg border p-4 text-sm ${
        network
          ? "border-warning/40 bg-warning-soft text-warning-soft-foreground"
          : "border-danger/40 bg-danger-soft text-danger-soft-foreground"
      }`}
    >
      {network ? (
        <>
          <p className="font-semibold">Can&apos;t reach the CallPilot API at {API_URL}.</p>
          <p className="mt-1">
            Start the backend with <code className="rounded bg-card/60 px-1 font-mono">scripts/dev.ps1</code> (or{" "}
            <code className="rounded bg-card/60 px-1 font-mono">uvicorn callpilot.api.main:app --port 8106</code>), then
            try again.
          </p>
        </>
      ) : (
        <>
          <p className="font-semibold">Something went wrong.</p>
          <p className="mt-1">{error instanceof Error ? error.message : String(error)}</p>
        </>
      )}
      {onRetry && (
        <button type="button" onClick={onRetry} className={cn(buttonVariants({ variant: "secondary" }), "mt-3")}>
          Try again
        </button>
      )}
    </div>
  );
}

export function EmptyState({
  title,
  children,
  action,
}: {
  title?: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-2 px-4 py-8 text-center">
      {title && <p className="text-sm font-semibold text-foreground">{title}</p>}
      {children && <p className="max-w-md text-sm text-muted-foreground">{children}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

export { Button, buttonVariants, type ButtonProps } from "./button";

/** Text input and select styles; same height as a default button so they line up in a row. */
export const input =
  "block h-control w-full rounded-md border border-input bg-card px-3 text-sm text-foreground shadow-sm transition-colors duration-150 placeholder:text-subtle-foreground hover:border-subtle-foreground disabled:opacity-60";

export function TextLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link href={href} className="font-medium text-primary underline-offset-4 hover:underline">
      {children}
    </Link>
  );
}

/** Table wrapper with horizontal scroll on small screens. */
export function Table({ children, caption }: { children: ReactNode; caption?: string }) {
  return (
    <div className="-mx-4 overflow-x-auto sm:-mx-6">
      <table className="min-w-full text-left text-sm tabular-nums [&_tbody_tr]:transition-colors [&_tbody_tr]:duration-150 [&_tbody_tr:hover]:bg-muted/60">
        {caption && <caption className="sr-only">{caption}</caption>}
        {children}
      </table>
    </div>
  );
}

export const th =
  "whitespace-nowrap border-b border-border px-3 py-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground first:pl-4 last:pr-4 sm:first:pl-6 sm:last:pr-6";
export const td =
  "border-b border-border px-3 py-3 align-top text-foreground first:pl-4 last:pr-4 sm:first:pl-6 sm:last:pr-6";
