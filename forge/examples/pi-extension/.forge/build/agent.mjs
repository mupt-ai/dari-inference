// examples/pi-extension/agent.ts
import { defineAgent } from "@mupt-ai/forge";
var agent_default = defineAgent(async ({ init, payload }) => {
  const agent = await init({
    model: "anthropic/claude-sonnet-4-6",
    extensions: ["./.pi/extensions/hello.ts"]
  });
  const session = await agent.session(payload.sessionId);
  return session.prompt(payload.message ?? "Use the hello tool to greet Forge.");
});
export {
  agent_default as default
};
//# sourceMappingURL=agent.mjs.map
