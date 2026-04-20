import * as Sentry from "@sentry/node";

import type { Settings } from "./settings.ts";

export function initSentry(settings: Settings): boolean {
	if (!settings.sentryDsn) {
		return false;
	}
	Sentry.init({
		dsn: settings.sentryDsn,
		environment: settings.dariEnv,
		release: settings.sentryRelease,
		tracesSampleRate: settings.sentryTracesSampleRate,
		sendDefaultPii: false,
		// import-in-the-middle breaks `export *` re-exports in @mariozechner/pi-ai,
		// causing `getEnvApiKey` to disappear from the package entrypoint at link time.
		registerEsmLoaderHooks: { exclude: [/@mariozechner\/pi-ai/] },
	});
	Sentry.setTag("service", "pi-worker");
	return true;
}

export { Sentry };
