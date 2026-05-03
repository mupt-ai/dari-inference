import { defineAgent } from "@mupt-ai/forge";

type Payload = { message?: string; sessionId?: string };

export default defineAgent<Payload>(async ({ init, payload }) => {
  const agent = await init({ instructions: "HTTP runtime e2e instructions" });
  try {
    const session = await agent.session(payload.sessionId ?? "http-e2e");
    return await session.step(payload.message ?? "hello from http e2e");
  } finally {
    await agent.destroy();
  }
});
