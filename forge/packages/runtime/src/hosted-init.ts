import { CloudRunner, SelfHostedRunner } from "@mupt-ai/forge-runners";

export function createManagedRunner(apiUrl: string, token?: string): CloudRunner {
  return new CloudRunner({ apiUrl, token });
}

export function createSelfHostedRunner(apiUrl: string, token?: string): SelfHostedRunner {
  return new SelfHostedRunner({ apiUrl, token });
}
