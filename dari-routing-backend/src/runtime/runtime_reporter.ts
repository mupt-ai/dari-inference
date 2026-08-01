import type { RoutingDecision } from "@dari/router-core";
import type { ProviderAttemptReport } from "../telemetry/report";
import type { SelectorRun } from "../strategies/routing";
import type { ProviderStreamOutcome } from "./provider_stream_outcome";

export type ReportableProviderOutcome =
  | (Extract<ProviderStreamOutcome, { status: "completed" }> & {
      responseBody: Record<string, unknown>;
      providerLatencyMs: number;
    })
  | (Exclude<ProviderStreamOutcome, { status: "completed" }> & {
      providerLatencyMs: number;
    });

export type RoutedRuntimeReporter = {
  attachSelectorRun(run: SelectorRun): void;
  attachSpeculativeSelectorRun(run: SelectorRun, servingDecision: RoutingDecision): void;
  attachDecision(decision: RoutingDecision): void;
  attachFallbackDecision(decision: RoutingDecision | undefined): void;
  attachServingDecision(decision: RoutingDecision): void;
  attachConversationTitle(title: Promise<string | null>): void;
  recordProviderAttempt(attempt: ProviderAttemptReport): void;
  attachDecisionDetails(details: Record<string, unknown>): void;
  attachAdoptedSelectorOutput(adopted: {
    outputText: string | null;
    reason: string;
    candidates: readonly { model: string; reasoningEffort: string }[];
  }): void;
  waitForPrefixEntryWrite(): Promise<void>;
  reportSelectorFailure(error: unknown): void;
  reportFailure(error: unknown): void;
  reportProviderOutcome(args: ReportableProviderOutcome): void;
};

export type ExperimentRoutedRuntimeReporter = RoutedRuntimeReporter & {
  decisionDetails: Record<string, unknown>;
};

export function createExperimentRoutedRuntimeReporter(): ExperimentRoutedRuntimeReporter {
  const reporter: ExperimentRoutedRuntimeReporter = {
    decisionDetails: {},
    attachSelectorRun() {},
    attachSpeculativeSelectorRun() {},
    attachDecision() {},
    attachFallbackDecision() {},
    attachServingDecision() {},
    attachConversationTitle() {},
    recordProviderAttempt() {},
    attachAdoptedSelectorOutput() {},
    attachDecisionDetails(details) {
      reporter.decisionDetails = { ...reporter.decisionDetails, ...details };
    },
    async waitForPrefixEntryWrite() {},
    reportSelectorFailure() {},
    reportFailure() {},
    reportProviderOutcome() {},
  };
  return reporter;
}
