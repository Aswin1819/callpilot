import { Suspense } from "react";
import { Spinner } from "@/components/ui";
import { CallReview } from "./CallReview";

/** `/calls/[id]` - post-call review. */
export default function Page() {
  return (
    <Suspense fallback={<Spinner />}>
      <CallReview />
    </Suspense>
  );
}
