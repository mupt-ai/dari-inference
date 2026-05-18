export default function toolGuardExtension(pi) {
  pi.on("tool_call", async (event) => {
    if (event.toolName !== "bash") {
      return undefined;
    }

    const command = String(event.input?.command ?? "");
    if (!command.includes("E2E_EXTENSION_BLOCK_ME")) {
      return undefined;
    }

    return {
      block: true,
      reason: "tool-guard-blocked-e2e"
    };
  });
}
