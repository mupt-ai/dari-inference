import { defineAgent, type ToolDef } from "@mupt-ai/forge";

type SupportPayload = {
  message: string;
  sessionId?: string;
  cwd?: string;
};

type SupportEnv = {
  SUPPORT_AGENT_CWD?: string;
};

const saveDraft: ToolDef = {
  name: "save_draft",
  description: "Save a draft support reply for a human teammate to review.",
  parameters: {
    type: "object",
    properties: {
      reply: { type: "string" },
    },
    required: ["reply"],
  },
  source: "custom",
  execution: "local",
  async execute(args, ctx) {
    const reply = typeof args === "object" && args !== null && "reply" in args ? String((args as { reply?: unknown }).reply ?? "") : "";
    await ctx.sandbox.mkdir("drafts", { recursive: true });
    await ctx.sandbox.writeFile(`drafts/${ctx.sessionId}.md`, reply);
    return `Saved draft for ${ctx.sessionId}`;
  },
};

export default defineAgent<SupportPayload, SupportEnv>(async ({ id, init, payload, env }) => {
  const agent = await init({
    id: `support-${id}`,
    model: "anthropic/claude-sonnet-4-6",
    cwd: payload.cwd ?? env.SUPPORT_AGENT_CWD,
    instructions: "You are a support agent. Ground answers in the local knowledge base.",
    tools: [saveDraft],
    sandbox: "local",
  });

  try {
    const session = await agent.session(payload.sessionId ?? "customer");
    const research = await session.task(`Search ./knowledge-base for articles relevant to this customer message and summarize the useful facts:\n\n${payload.message}`);

    return await session.skill("answer-support", {
      args: {
        customerMessage: payload.message,
        research: research.text,
      },
    });
  } finally {
    await agent.destroy();
  }
});
