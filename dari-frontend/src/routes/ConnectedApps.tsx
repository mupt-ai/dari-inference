import { useOutletContext } from "react-router-dom";

import { ConnectedApps as ConnectedAppList } from "@/components/ConnectedApps";
import type { AppContext } from "@/routes/AppLayout";

export default function ConnectedApps() {
  const ctx = useOutletContext<AppContext>();
  return (
    <div className="px-6 py-6">
      <h1 className="mb-6 text-xl font-medium">Connected Apps</h1>
      <ConnectedAppList organizationId={ctx.currentOrg.id} />
    </div>
  );
}
