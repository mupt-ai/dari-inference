import * as Sentry from "@sentry/node";

import type { Settings } from "./settings.ts";

export function initSentry(settings: Settings): boolean {
	if (!settings.sentryDsn) {
		return false;
	}
	Sentry.init({
		dsn: settings.sentryDsn,
		environment: settings.sentryEnvironment,
		release: settings.sentryRelease,
		tracesSampleRate: settings.sentryTracesSampleRate,
		sendDefaultPii: false,
	});
	Sentry.setTag("service", "pi-worker");
	return true;
}

export { Sentry };
