import type { CandidateOutcome, RouterPolicyRow } from "./router_policy_dataset.js";

export type PreferenceReason = "pass_over_fail" | "reliability" | "cheaper_passer" | "all_failed_cost";

export interface RouterPreference {
  chosenModelId: string;
  rejectedModelId: string;
  weight: number;
  reason: PreferenceReason;
  chosenReliability: number;
  rejectedReliability: number;
}

export interface RouterDpoRow extends RouterPolicyRow {
  preferences: RouterPreference[];
}

interface RawPreference extends Omit<RouterPreference, "weight"> {
  rawWeight: number;
}

export function smoothedReliability(outcome: CandidateOutcome): number {
  // Beta(1, 1) posterior mean. In particular, a one-off Fable pass is less
  // certain than a candidate that passed all three independently graded runs.
  return (outcome.passes + 1) / (outcome.attempts + 2);
}

export function buildPreferences(outcomes: readonly CandidateOutcome[]): RouterPreference[] {
  const raw: RawPreference[] = [];
  for (let left = 0; left < outcomes.length; left += 1) {
    for (let right = left + 1; right < outcomes.length; right += 1) {
      const preference = compareOutcomes(outcomes[left] as CandidateOutcome, outcomes[right] as CandidateOutcome);
      if (preference) raw.push(preference);
    }
  }
  if (raw.length === 0) return [];

  const anyObservedPass = outcomes.some((outcome) => outcome.passes > 0);
  const decisionWeight = anyObservedPass ? 1 : 0.05;
  const rawTotal = raw.reduce((sum, preference) => sum + preference.rawWeight, 0);
  return raw.map(({ rawWeight, ...preference }) => ({
    ...preference,
    weight: (decisionWeight * rawWeight) / rawTotal,
  }));
}

export function buildDpoRow(row: RouterPolicyRow): RouterDpoRow {
  const preferences = buildPreferences(row.outcomes);
  if (preferences.length === 0) throw new Error(`No comparable candidate outcomes for ${row.meta.decisionId}`);
  return { ...row, preferences };
}

function compareOutcomes(left: CandidateOutcome, right: CandidateOutcome): RawPreference | undefined {
  const leftPassed = left.passes > 0;
  const rightPassed = right.passes > 0;
  const leftReliability = smoothedReliability(left);
  const rightReliability = smoothedReliability(right);

  if (leftPassed !== rightPassed) {
    const [chosen, rejected, chosenReliability, rejectedReliability] = leftPassed
      ? [left, right, leftReliability, rightReliability]
      : [right, left, rightReliability, leftReliability];
    return {
      chosenModelId: chosen.modelId,
      rejectedModelId: rejected.modelId,
      reason: "pass_over_fail",
      chosenReliability,
      rejectedReliability,
      rawWeight: 1 + 2 * Math.abs(chosenReliability - rejectedReliability),
    };
  }

  if (leftPassed && rightPassed && leftReliability !== rightReliability) {
    const [chosen, rejected, chosenReliability, rejectedReliability] = leftReliability > rightReliability
      ? [left, right, leftReliability, rightReliability]
      : [right, left, rightReliability, leftReliability];
    return {
      chosenModelId: chosen.modelId,
      rejectedModelId: rejected.modelId,
      reason: "reliability",
      chosenReliability,
      rejectedReliability,
      rawWeight: 0.5 + 2 * Math.abs(chosenReliability - rejectedReliability),
    };
  }

  if (left.costRung === right.costRung) return undefined;
  const [chosen, rejected, chosenReliability, rejectedReliability] = left.costRung < right.costRung
    ? [left, right, leftReliability, rightReliability]
    : [right, left, rightReliability, leftReliability];
  const reason: PreferenceReason = leftPassed ? "cheaper_passer" : "all_failed_cost";
  return {
    chosenModelId: chosen.modelId,
    rejectedModelId: rejected.modelId,
    reason,
    chosenReliability,
    rejectedReliability,
    rawWeight: (leftPassed ? 0.15 : 0.02) * Math.abs(chosen.costRung - rejected.costRung),
  };
}
