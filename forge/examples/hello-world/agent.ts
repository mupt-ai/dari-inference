import { defineAgent } from "@mupt-ai/forge";

export default defineAgent(async ({ init, payload }) => {
  const agent = await init({ model: "anthropic/claude-sonnet-4-6" });
  const session = await agent.session((payload as { sessionId?: string }).sessionId);
  return session.prompt((payload as { message?: string }).message ?? "Hello from Forge");
});
