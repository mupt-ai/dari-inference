import { apiFetch } from "@/lib/api";

export type DreamerStatus = {
  running: boolean;
  available: boolean;
  sandbox_id: string | null;
  started_at: string | null;
  home: string;
  idle_stop_minutes: number;
  lifetime_minutes: number;
};

const path = (organizationId: string) => `/v1/organizations/${organizationId}/dreamer`;

export function getDreamer(organizationId: string): Promise<DreamerStatus> {
  return apiFetch<DreamerStatus>(path(organizationId));
}

export function startDreamer(organizationId: string): Promise<DreamerStatus> {
  return apiFetch<DreamerStatus>(`${path(organizationId)}/start`, { method: "POST" });
}

export function stopDreamer(organizationId: string): Promise<DreamerStatus> {
  return apiFetch<DreamerStatus>(`${path(organizationId)}/stop`, { method: "POST" });
}
