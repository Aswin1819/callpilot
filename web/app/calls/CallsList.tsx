"use client";

import { api } from "@/lib/api";
import { useApi } from "@/lib/useApi";
import { CallsTable } from "@/components/CallsTable";
import { Card, ErrorNotice, PageHeader, Spinner } from "@/components/ui";

export function CallsList() {
  const calls = useApi(() => api.calls({ limit: 200 }), [], 10000);
  return (
    <>
      <PageHeader
        title="Calls"
        subtitle="Browser test calls and simulated callees, newest first. Open one to review it."
      />
      <Card>
        {calls.error && !calls.data ? (
          <ErrorNotice error={calls.error} />
        ) : !calls.data ? (
          <Spinner />
        ) : (
          <CallsTable calls={calls.data} />
        )}
      </Card>
    </>
  );
}
