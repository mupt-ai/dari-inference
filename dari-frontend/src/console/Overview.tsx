import { useState } from "react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { ConnectDialog, ConnectGuide } from "@/console/Connect";
import { projectType, useProject } from "@/console/ConsoleShell";
import {
  CopyField,
  ErrorNotice,
  Loading,
  PageTitle,
  Panel,
  Row,
  Rows,
  Tiles,
  UsageChart,
  compact,
  count,
  usageTiles,
  useLoad,
} from "@/console/parts";
import { getLinkAppUsage, type LinkUsage } from "@/lib/link";
import { formatDate } from "@/lib/utils";

export default function Overview() {
  const { currentOrg, project } = useProject();
  const [connecting, setConnecting] = useState(false);
  const { data: usage, error } = useLoad(
    () => getLinkAppUsage(currentOrg.id, project.client_id),
    [currentOrg.id, project.client_id],
  );
  // Until someone connects, connecting is all there is to show.
  const fresh = usage !== null && usage.connections === 0 && usage.total.requests === 0;

  return (
    <>
      <PageTitle
        action={
          usage && !fresh ? (
            <Button size="sm" onClick={() => setConnecting(true)}>
              Connect
            </Button>
          ) : null
        }
      >
        {project.name}
      </PageTitle>
      {error ? (
        <ErrorNotice>{error}</ErrorNotice>
      ) : usage === null ? (
        <Loading />
      ) : fresh ? (
        <ConnectGuide project={project} />
      ) : (
        <div className="flex flex-col gap-4">
          <Tiles
            tiles={[
              {
                label: "Users",
                value: count.format(usage.connections),
                detail: `${count.format(usage.total.users)} active in 30 days`,
              },
              ...usageTiles(usage),
            ]}
          />
          <UsageChart usage={usage} />
          <div className="grid gap-4 lg:grid-cols-2">
            <ModelsPanel usage={usage} />
            <Panel
              title="Project"
              action={
                <Link
                  to={`/projects/${project.client_id}/settings`}
                  className="text-[13px] text-muted-foreground hover:text-foreground"
                >
                  Settings
                </Link>
              }
            >
              <Rows>
                <Row label="Client ID">
                  <div className="w-64 max-w-full">
                    <CopyField label="Client ID" value={project.client_id} />
                  </div>
                </Row>
                <Row label="Type">{projectType(project)}</Row>
                <Row label="Redirect URIs">
                  {count.format(project.redirect_uris.length)}
                </Row>
                <Row label="Created">{formatDate(project.created_at)}</Row>
              </Rows>
            </Panel>
          </div>
        </div>
      )}
      <ConnectDialog project={project} open={connecting} onOpenChange={setConnecting} />
    </>
  );
}

// Each model the requests named, with its share of them.
export function ModelsPanel({ usage }: { usage: LinkUsage }) {
  const most = Math.max(1, ...usage.models.map((model) => model.requests));
  return (
    <Panel title="Models" help="The models requests named over the last 30 days.">
      {usage.models.length === 0 ? (
        <p className="px-4 py-3 text-sm text-muted-foreground">
          No requests in the last 30 days.
        </p>
      ) : (
        <table className="w-full table-fixed text-sm">
          <thead>
            <tr className="border-b border-border text-left text-xs text-faint">
              <th scope="col" className="px-4 py-2 font-medium">
                Model
              </th>
              <th scope="col" className="hidden w-24 px-3 py-2 font-medium sm:table-cell">
                <span className="sr-only">Share</span>
              </th>
              <th scope="col" className="w-24 px-3 py-2 text-right font-medium">
                Requests
              </th>
              <th scope="col" className="w-20 px-4 py-2 text-right font-medium">
                Tokens
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {usage.models.map((model) => (
              <tr key={model.model ?? ""}>
                <td className="px-4 py-2">
                  <code className="block truncate font-mono text-xs">
                    {model.model ?? "Unknown"}
                  </code>
                </td>
                <td className="hidden px-3 py-2 sm:table-cell">
                  <span className="block h-1.5 w-full overflow-hidden rounded-full bg-muted">
                    <span
                      className="block h-full rounded-full bg-brand"
                      style={{ width: `${(model.requests / most) * 100}%` }}
                    />
                  </span>
                </td>
                <td className="px-3 py-2 text-right tabular-nums">
                  {count.format(model.requests)}
                </td>
                <td
                  className="px-4 py-2 text-right tabular-nums"
                  title={count.format(model.tokens)}
                >
                  {compact.format(model.tokens)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}
