import { describe, expect, test } from "bun:test";

import { LOCAL_ROUTING_PATH, resolveRoutingUrl } from "../src/lib/env";
import {
  defaultRouterEndpointBase,
  routerChatCompletionsEndpoint,
} from "../src/lib/routingEndpoints";

describe("resolveRoutingUrl", () => {
  test("uses the same-origin routing proxy when no override is configured", () => {
    expect(resolveRoutingUrl(undefined, "http://localhost:49152/")).toBe(
      `http://localhost:49152${LOCAL_ROUTING_PATH}`,
    );
    expect(resolveRoutingUrl("  ", "https://dari.local")).toBe(
      `https://dari.local${LOCAL_ROUTING_PATH}`,
    );
  });

  test("retains and normalizes an explicit routing URL override", () => {
    expect(
      resolveRoutingUrl(
        " https://routing.example.test/base/// ",
        "http://localhost:49152",
      ),
    ).toBe("https://routing.example.test/base");
  });

  test("falls back to a relative proxy path outside a browser", () => {
    expect(resolveRoutingUrl(undefined)).toBe(LOCAL_ROUTING_PATH);
  });
});

describe("routing endpoints", () => {
  test("builds default and named router endpoints beneath the selected origin", () => {
    const routingUrl = "http://localhost:49152/_routing";

    expect(defaultRouterEndpointBase(routingUrl)).toBe(
      "http://localhost:49152/_routing/v1",
    );
    expect(routerChatCompletionsEndpoint(routingUrl, "router_123", true)).toBe(
      "http://localhost:49152/_routing/v1/chat/completions",
    );
    expect(routerChatCompletionsEndpoint(routingUrl, "router_123", false)).toBe(
      "http://localhost:49152/_routing/router_123/chat/completions",
    );
  });
});
