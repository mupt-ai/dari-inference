import { apiFetch, apiFetchText } from "@/lib/api";
import type { Router } from "@/lib/auth";

// A router spec is a whole router as one YAML file with no credentials: the
// file `dari router apply` takes and `dari router get --yaml` prints.

export async function getRouterSpecYaml(
  organizationId: string,
  routerId: string,
): Promise<string> {
  return apiFetchText(
    `/v1/organizations/${organizationId}/routers/${encodeURIComponent(routerId)}/spec?format=yaml`,
  );
}

// Updates the router named like the spec, or creates one.
export async function applyRouterSpecYaml(
  organizationId: string,
  specYaml: string,
): Promise<Router> {
  return apiFetch<Router>(`/v1/organizations/${organizationId}/routers/apply`, {
    method: "POST",
    body: { spec_yaml: specYaml },
  });
}
