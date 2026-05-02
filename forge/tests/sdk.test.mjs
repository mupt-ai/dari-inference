import test from "node:test";
import assert from "node:assert/strict";
import { defineAgent } from "../packages/sdk/dist/index.js";

test("defineAgent returns the provided handler", async () => {
  const handler = async ({ payload }) => ({ ok: true, payload });
  const agent = defineAgent(handler);
  assert.equal(agent, handler);
  assert.deepEqual(await agent({ id: "invocation", payload: { message: "hi" }, env: {}, init: async () => { throw new Error("unused"); } }), {
    ok: true,
    payload: { message: "hi" },
  });
});
