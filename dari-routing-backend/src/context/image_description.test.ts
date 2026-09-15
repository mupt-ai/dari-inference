import { afterEach, beforeEach, expect, test } from "bun:test";

import type { InteractionImage, InteractionRequest } from "../interaction/types";
import type { completeInteractionModel } from "../providers/pi";
import {
  describeImage,
  describeInteractionImages,
  IMAGE_DESCRIPTION_PROMPT,
} from "./image_description";

type CompleteModel = typeof completeInteractionModel;
type CompleteArgs = Parameters<CompleteModel>[0];

const IMAGE: InteractionImage = {
  type: "image",
  url: "data:image/png;base64,SCREENSHOT_BYTES",
  detail: "high",
};

function completion(text: string, stopReason = "stop"): ReturnType<CompleteModel> {
  return Promise.resolve({
    message: {
      role: "assistant",
      content: [{ type: "text", text }],
      stopReason,
    },
    source: { provider: "openai", api: "openai-responses", model: "gpt-5.6-luna" },
  });
}

beforeEach(() => {
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "sk-selector";
  process.env.DARI_IMAGE_DESCRIPTION_MODEL = "openai/gpt-5.6-luna";
});

afterEach(() => {
  delete process.env.DARI_ROUTING_SELECTOR_API_KEY;
  delete process.env.DARI_IMAGE_DESCRIPTION_MODEL;
});

test("describeImage sends the prompt and image at low detail and returns one line", async () => {
  const calls: CompleteArgs[] = [];
  const description = await describeImage(IMAGE, IMAGE_DESCRIPTION_PROMPT, (args) => {
    calls.push(args);
    return completion("  A terminal screenshot that is\nmostly monospaced text with one error line.  ");
  });

  expect(description).toBe(
    "A terminal screenshot that is mostly monospaced text with one error line.",
  );
  expect(calls).toHaveLength(1);
  expect(calls[0]!.model).toBe("openai/gpt-5.6-luna");
  expect(calls[0]!.apiKey).toBe("sk-selector");
  expect(calls[0]!.selectedReasoningEffort).toBe("off");
  expect(calls[0]!.request.items).toEqual([
    {
      type: "message",
      role: "user",
      content: [
        { type: "text", text: IMAGE_DESCRIPTION_PROMPT },
        { type: "image", url: IMAGE.url, detail: "low" },
      ],
      contentShape: "parts",
    },
  ]);
});

test("describeImage accepts a caller-supplied prompt", async () => {
  let prompt: unknown;
  await describeImage(IMAGE, "Is this a table?", (args) => {
    const item = args.request.items[0];
    prompt = item?.type === "message" ? item.content[0] : undefined;
    return completion("Yes, a table.");
  });
  expect(prompt).toEqual({ type: "text", text: "Is this a table?" });
});

test("describeImage returns null on provider errors, empty output, and a missing key", async () => {
  expect(await describeImage(IMAGE, undefined, () => completion("", "error"))).toBeNull();
  expect(await describeImage(IMAGE, undefined, () => completion("   "))).toBeNull();
  expect(
    await describeImage(IMAGE, undefined, () => Promise.reject(new Error("boom"))),
  ).toBeNull();
  delete process.env.DARI_ROUTING_SELECTOR_API_KEY;
  let called = false;
  expect(
    await describeImage(IMAGE, undefined, () => {
      called = true;
      return completion("unused");
    }),
  ).toBeNull();
  expect(called).toBe(false);
});

test("describeImage requires the description model", async () => {
  delete process.env.DARI_IMAGE_DESCRIPTION_MODEL;
  await expect(describeImage(IMAGE, undefined, () => completion("unused"))).rejects.toThrow(
    "DARI_IMAGE_DESCRIPTION_MODEL is required.",
  );
});

test("describeInteractionImages describes each distinct image once and skips failures", async () => {
  const described: string[] = [];
  const interaction: InteractionRequest = {
    sourceProtocol: "openai_chat",
    items: [
      {
        type: "message",
        role: "user",
        content: [
          { type: "text", text: "Compare these." },
          { type: "image", url: "data:image/png;base64,ONE" },
          { type: "image", url: "data:image/png;base64,ONE" },
        ],
        contentShape: "parts",
      },
      {
        type: "tool_result",
        callId: "call_1",
        kind: "function",
        name: "screenshot",
        output: [{ type: "image", url: "data:image/png;base64,TWO" }],
        outputShape: "parts",
      },
      {
        type: "message",
        role: "user",
        content: [{ type: "image", url: "data:image/png;base64,BROKEN" }],
        contentShape: "parts",
      },
    ],
    tools: [],
    generation: {},
    stream: false,
  };

  const descriptions = await describeInteractionImages(interaction, async (image) => {
    described.push(image.url);
    if (image.url.endsWith("BROKEN")) return null;
    return `Described ${image.url.slice(-3)}`;
  });

  expect([...descriptions]).toEqual([
    ["data:image/png;base64,ONE", "Described ONE"],
    ["data:image/png;base64,TWO", "Described TWO"],
  ]);
  expect(described.sort()).toEqual([
    "data:image/png;base64,BROKEN",
    "data:image/png;base64,ONE",
    "data:image/png;base64,TWO",
  ]);

  // Successful descriptions are cached for the next turn; failures are retried.
  const secondPass: string[] = [];
  const again = await describeInteractionImages(interaction, async (image) => {
    secondPass.push(image.url);
    return "Retried";
  });
  expect(secondPass).toEqual(["data:image/png;base64,BROKEN"]);
  expect(again.get("data:image/png;base64,ONE")).toBe("Described ONE");
  expect(again.get("data:image/png;base64,BROKEN")).toBe("Retried");
});
