import type { Benchmark, Setting } from "./data";

export function dollars(value: number): string {
  if (value === 0) return "$0";
  return `$${value.toFixed(value < 0.1 ? 3 : 2)}`;
}

/** An accuracy tick; the headroom above 100% is left unlabelled. */
export function accuracyTick(value: number): string {
  return value > 100 ? "" : `${value.toFixed(value % 1 === 0 ? 0 : 1)}%`;
}

export function settingName(setting: Setting): string {
  return setting.note ? `${setting.label} (${setting.note})` : setting.label;
}

export function settingOf(benchmark: Benchmark, id: string): Setting {
  const setting = benchmark.settings.find((entry) => entry.id === id);
  if (!setting) throw new Error(`${benchmark.id} has no setting ${id}`);
  return setting;
}
