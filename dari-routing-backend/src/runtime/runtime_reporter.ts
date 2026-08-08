import type { RoutingDecision } from "@mupt-ai/dari-router";
import type { InteractionOutput } from "../interaction/types";
import type { SelectorRun } from "../strategies/routing";

export type ReportableProviderOutcome =
  | {
      status: "completed";
      output: InteractionOutput;
      responseBody: Record<string, unknown>;
      providerLatencyMs: number;
    }
  | {
      status: "provider_error";
      message: Record<string, unknown>;
      providerLatencyMs: number;
    }
  | {
      status: "aborted";
      providerLatencyMs: number;
    };

export type ProviderAttemptReport = {
  model: string;
  reasoning_effort: string;
  role: "primary" | "fallback";
  attempt: number;
  outcome: "completed" | "error" | "terminal_error";
};

export type ConversationTitleResult = {
  claimToken: string;
  title: string;
};

export type RoutedRuntimeReporter = {
  attachSelectorRun(run: SelectorRun): void;
  attachSpeculativeSelectorRun(run: SelectorRun, servingDecision: RoutingDecision): void;
  attachDecision(decision: RoutingDecision): void;
  attachFallbackDecision(decision: RoutingDecision | undefined): void;
  attachServingDecision(decision: RoutingDecision): void;
  attachConversationTitle(title: Promise<ConversationTitleResult | null>): void;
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
