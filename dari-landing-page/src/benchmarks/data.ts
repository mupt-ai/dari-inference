/**
 * The benchmarks on the home page, copied by hand from three SelfBench releases (selfbench.dev,
 * released 2026-10-28 to 2026-11-02). Each is a repository's own merged pull requests, run as tasks.
 */

export type Setting = {
  id: string;
  label: string;
  /** The reasoning level, drawn faint after the label. */
  note?: string;
  vendor: string;
  harness?: string;
  /** Percent of tasks passed. */
  accuracy: number;
  costPerTask: number;
};

export type Benchmark = {
  id: string;
  title: string;
  /** The repository the tasks come from. */
  repo: { fullName: string; avatar: string };
  tasks: number;
  /** The benchmark's page on SelfBench. */
  source: string;
  /** The Dari Router's setting, and the setting the headline compares it with. */
  dari: string;
  compareTo: string;
  settings: Setting[];
};

export const BENCHMARKS: Benchmark[] = [
  {
    id: "pi",
    title: "earendil-works/pi",
    repo: { fullName: "earendil-works/pi", avatar: "https://avatars.githubusercontent.com/u/207902832?v=4" },
    tasks: 43,
    source: "https://selfbench.dev/earendil-works/pi",
    dari: "dari/routing|pi|default",
    compareTo: "claude-opus-5-5|claude-code|high",
    settings: [
      { id: "gpt-6.1-sol|pi|high", label: "GPT-6.1 Sol (Pi)", note: "High", vendor: "openai", harness: "Pi", accuracy: 88.3721, costPerTask: 0.525654 },
      { id: "dari/routing|pi|default", label: "Dari Router", vendor: "dari", harness: "Pi", accuracy: 86.0465, costPerTask: 0.402225 },
      { id: "gpt-6.1-sol|codex|low", label: "GPT-6.1 Sol (Codex)", note: "Low", vendor: "openai", harness: "Codex", accuracy: 83.7209, costPerTask: 0.355019 },
      { id: "gpt-6.1-sol|codex|high", label: "GPT-6.1 Sol (Codex)", note: "High", vendor: "openai", harness: "Codex", accuracy: 83.7209, costPerTask: 0.553773 },
      { id: "typesafe/jev-router|pi|default", label: "Jev Router", vendor: "typesafe", harness: "Pi", accuracy: 83.7209, costPerTask: 0.804651 },
      { id: "gpt-6-sol|codex|high", label: "GPT-6 Sol", note: "High", vendor: "openai", harness: "Codex", accuracy: 83.7209, costPerTask: 1.023063 },
      { id: "claude-opus-5-5|claude-code|high", label: "Claude Opus 5.5", note: "High", vendor: "anthropic", harness: "Claude Code", accuracy: 83.7209, costPerTask: 1.444503 },
      { id: "mistralai/mistral-large-4-0|pi|high", label: "Mistral Large 4", note: "High", vendor: "mistralai", harness: "Pi", accuracy: 83.7209, costPerTask: 1.477154 },
      { id: "claude-haiku-5-5|claude-code|low", label: "Claude Haiku 5.5", note: "Low", vendor: "anthropic", harness: "Claude Code", accuracy: 79.0698, costPerTask: 0.133801 },
      { id: "claude-opus-5-5|claude-code|low", label: "Claude Opus 5.5", note: "Low", vendor: "anthropic", harness: "Claude Code", accuracy: 79.0698, costPerTask: 0.61016 },
      { id: "glm-5.3|pi|high", label: "GLM 5.3", note: "High", vendor: "z-ai", harness: "Pi", accuracy: 79.0698, costPerTask: 1.32014 },
      { id: "gpt-6-sol|codex|low", label: "GPT-6 Sol", note: "Low", vendor: "openai", harness: "Codex", accuracy: 76.7442, costPerTask: 0.40075 },
      { id: "kimi-k3|pi|high", label: "Kimi K3", note: "High", vendor: "moonshotai", harness: "Pi", accuracy: 76.7442, costPerTask: 1.292128 },
      { id: "claude-haiku-5-5|claude-code|high", label: "Claude Haiku 5.5", note: "High", vendor: "anthropic", harness: "Claude Code", accuracy: 74.4186, costPerTask: 0.34343 },
      { id: "gpt-6-luna|codex|high", label: "GPT-6 Luna", note: "High", vendor: "openai", harness: "Codex", accuracy: 65.1163, costPerTask: 0.028264 },
      { id: "gpt-6-luna|codex|low", label: "GPT-6 Luna", note: "Low", vendor: "openai", harness: "Codex", accuracy: 55.814, costPerTask: 0.024339 },
    ],
  },
  {
    id: "dub-link",
    title: "dubinc/dub.link",
    repo: { fullName: "dubinc/dub.link", avatar: "https://avatars.githubusercontent.com/u/153106492?v=4" },
    tasks: 21,
    source: "https://selfbench.dev/dubinc/dub.link",
    dari: "dari/routing|pi|default",
    compareTo: "gpt-6.1-sol|codex|high",
    settings: [
      { id: "claude-opus-5-5|claude-code|high", label: "Claude Opus 5.5", note: "High", vendor: "anthropic", harness: "Claude Code", accuracy: 80.9524, costPerTask: 2.460062 },
      { id: "dari/routing|pi|default", label: "Dari Router", vendor: "dari", harness: "Pi", accuracy: 76.1905, costPerTask: 0.656976 },
      { id: "gpt-6.1-sol|codex|high", label: "GPT-6.1 Sol", note: "High", vendor: "openai", harness: "Codex", accuracy: 76.1905, costPerTask: 0.862079 },
      { id: "claude-opus-5-5|claude-code|low", label: "Claude Opus 5.5", note: "Low", vendor: "anthropic", harness: "Claude Code", accuracy: 71.4286, costPerTask: 0.902619 },
      { id: "claude-haiku-5-5|claude-code|high", label: "Claude Haiku 5.5", note: "High", vendor: "anthropic", harness: "Claude Code", accuracy: 66.6667, costPerTask: 0.547708 },
      { id: "claude-haiku-5-5|claude-code|low", label: "Claude Haiku 5.5", note: "Low", vendor: "anthropic", harness: "Claude Code", accuracy: 57.1429, costPerTask: 0.152532 },
      { id: "gpt-6-luna|codex|high", label: "GPT-6 Luna", note: "High", vendor: "openai", harness: "Codex", accuracy: 42.8571, costPerTask: 0.065998 },
      { id: "gpt-6-luna|codex|low", label: "GPT-6 Luna", note: "Low", vendor: "openai", harness: "Codex", accuracy: 4.7619, costPerTask: 0.013 },
    ],
  },
  {
    id: "cal-diy",
    title: "calcom/cal.diy",
    repo: { fullName: "calcom/cal.diy", avatar: "https://avatars.githubusercontent.com/u/79145102?v=4" },
    tasks: 39,
    source: "https://selfbench.dev/calcom/cal.diy",
    dari: "dari/routing|pi|default",
    compareTo: "gpt-6.1-sol|codex|medium",
    settings: [
      { id: "claude-opus-5-5|claude-code|max", label: "Claude Opus 5.5", note: "Max", vendor: "anthropic", harness: "Claude Code", accuracy: 74.359, costPerTask: 6.390314 },
      { id: "dari/routing|pi|default", label: "Dari Router", vendor: "dari", harness: "Pi", accuracy: 69.2308, costPerTask: 0.216771 },
      { id: "gpt-6.1-sol|codex|medium", label: "GPT-6.1 Sol", note: "Medium", vendor: "openai", harness: "Codex", accuracy: 69.2308, costPerTask: 0.326608 },
      { id: "gpt-6.1-sol|codex|max", label: "GPT-6.1 Sol", note: "Max", vendor: "openai", harness: "Codex", accuracy: 69.2308, costPerTask: 0.55653 },
      { id: "typesafe/jev-router|pi|high", label: "Jev Router", note: "High", vendor: "typesafe", harness: "Pi", accuracy: 66.6667, costPerTask: 2.123102 },
      { id: "deepseek/deepseek-v4.1-flash-1017|pi|high", label: "DeepSeek V4.1 Flash 1017", note: "High", vendor: "deepseek", harness: "Pi", accuracy: 61.5385, costPerTask: 0.071818 },
      { id: "gpt-6-luna|codex|max", label: "GPT-6 Luna", note: "Max", vendor: "openai", harness: "Codex", accuracy: 53.8462, costPerTask: 0.047151 },
      { id: "gpt-6-luna|codex|medium", label: "GPT-6 Luna", note: "Medium", vendor: "openai", harness: "Codex", accuracy: 48.7179, costPerTask: 0.014534 },
    ],
  },
];
