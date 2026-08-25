export function defaultRouterEndpointBase(routingUrl: string): string {
  return `${routingUrl}/v1`;
}

export function routerChatCompletionsEndpoint(
  routingUrl: string,
  routerId: string,
  isDefault: boolean,
): string {
  const routerPath = isDefault ? "v1" : routerId;
  return `${routingUrl}/${routerPath}/chat/completions`;
}
