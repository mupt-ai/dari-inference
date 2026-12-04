/* TEST-ONLY preload (`bun --preload`) for a routing service run as its own
   process in device_link.test.ts: calls to Anthropic's API go to the stand-in
   at `STANDIN_ANTHROPIC_URL`, so a granted API key is served without leaving
   the machine. */

const standIn = process.env.STANDIN_ANTHROPIC_URL;
if (!standIn) throw new Error("STANDIN_ANTHROPIC_URL is not set.");
const realFetch = globalThis.fetch;
globalThis.fetch = Object.assign(
  (input: string | URL | Request, init?: RequestInit) => {
    const url = input instanceof Request ? input.url : String(input);
    if (!url.startsWith("https://api.anthropic.com/")) return realFetch(input, init);
    const redirected = `${standIn}${url.slice("https://api.anthropic.com".length)}`;
    return input instanceof Request ? realFetch(new Request(redirected, input), init) : realFetch(redirected, init);
  },
  realFetch,
) as typeof fetch;
