import { Suspense } from "react";
import { Spinner } from "@/components/ui";
import { LiveCall } from "./LiveCall";

/** `/call/[taskId]?enforce_hours=true|false` - live browser call. */
export default function Page() {
  return (
    <Suspense fallback={<Spinner />}>
      <LiveCall />
    </Suspense>
  );
}
