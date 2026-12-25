import { Suspense } from "react";
import { Spinner } from "@/components/ui";
import { CampaignDetail } from "./CampaignDetail";

/**
 * `/campaigns/[id]` - campaign detail and call queue.
 * The client component reads the id with useParams(), which needs a Suspense
 * boundary under Cache Components.
 */
export default function Page() {
  return (
    <Suspense fallback={<Spinner />}>
      <CampaignDetail />
    </Suspense>
  );
}
