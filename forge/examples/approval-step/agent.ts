import { defineAgent, type ModelResponse } from "@mupt-ai/forge";

type ApprovalPayload = {
  request: string;
  sessionId?: string;
  reviewerResponse?: ModelResponse;
};

export default defineAgent<ApprovalPayload>(async ({ init, payload }) => {
  const agent = await init({
    model: "anthropic/claude-sonnet-4-6",
    instructions: "Draft implementation plans for review before any work is executed.",
  });

  try {
    const session = await agent.session(payload.sessionId ?? "approval");
    const step = await session.step(`Draft a short implementation plan for review. Do not execute it yet.\n\nRequest: ${payload.request}`);

    if (step.type !== "model_request") return step;

    return await session.advance({
      type: "model_response",
      requestId: step.requestId,
      response: payload.reviewerResponse ?? { text: "Approved. Keep the implementation minimal and include tests." },
    });
  } finally {
    await agent.destroy();
  }
});
