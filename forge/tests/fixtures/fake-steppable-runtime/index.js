import fs from "node:fs";

export async function createSteppableSession(options) {
  fs.writeFileSync("inside-runtime.txt", JSON.stringify({ cwd: process.cwd(), options }));
  let last = null;
  return {
    async prompt(text) {
      last = {
        type: "model_request",
        sessionId: options.sessionId,
        requestId: "r1",
        request: {
          model: "fake",
          system: options.instructions,
          messages: [{ role: "user", content: text }],
          tools: [],
        },
      };
      return last;
    },
    async advance(input) {
      last = {
        type: "done",
        sessionId: options.sessionId,
        result: { text: input.response.text, messages: [] },
      };
      return last;
    },
    async snapshot() {
      return { last };
    },
    async restore(snapshot) {
      last = snapshot.last;
    },
    async dispose() {
      fs.writeFileSync("disposed.txt", "yes");
    },
  };
}
