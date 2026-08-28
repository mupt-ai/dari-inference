import type { InteractionOutput } from "../interaction/types";
import type { CatalogSkill, CodexSkillCatalog } from "./codex_skill_catalog";
import {
  normalizedAbsoluteSkillPath,
  resolvedSkillPath,
  type NormalizedSkillPath,
  type PathPlatform,
} from "./codex_skill_paths";
import { interactionToolInput } from "./interaction_tool_input";
import {
  executableCommand,
  restrictedShellSegments,
  trustedExecutableName,
  type ShellOperator,
} from "./restricted_shell_words";

const MAX_COMMAND_CHARS = 64 * 1024;
const MAX_SHELL_NESTING = 16;
const MAX_SKILL_PATH_CHARS = 16 * 1024;
const UNSAFE_DISPLAY_CHARACTERS = /[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/u;
const UNSAFE_COMMAND_CHARACTERS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/u;
const NO_VALUE_FLAGS = new Set<string>();
const BAT_VALUE_FLAGS = new Set([
  "--language",
  "--line-range",
  "--map-syntax",
  "--style",
  "--tabs",
  "--terminal-width",
  "--theme",
]);
const HEAD_TAIL_VALUE_FLAGS = new Set(["-c", "--bytes", "-n", "--lines"]);
const LESS_VALUE_FLAGS = new Set([
  "--LOG-FILE",
  "-j",
  "--jump-target",
  "--log-file",
  "-o",
  "-O",
  "-p",
  "--pattern",
  "-P",
  "--prompt",
  "--shift",
  "--tabs",
  "-x",
  "-y",
  "-z",
]);
const NL_VALUE_FLAGS = new Set([
  "--body-numbering",
  "--footer-numbering",
  "--header-numbering",
  "--join-blank-lines",
  "--number-format",
  "--number-separator",
  "--number-width",
  "--section-delimiter",
  "--starting-line-number",
  "-b",
  "-d",
  "-f",
  "-h",
  "-i",
  "-n",
  "-s",
  "-v",
  "-w",
]);
const AWK_VALUE_FLAGS = new Set(["-F", "-v"]);

export type CodexExecCommand = {
  callId: string;
  command: string;
  workdir?: string;
};

export function codexExecCommand(
  item: InteractionOutput["items"][number],
): CodexExecCommand | undefined {
  if (
    item.type !== "tool_call"
    || item.kind !== "function"
    || item.namespace !== undefined
    || item.name !== "exec_command"
  ) return undefined;
  const input = interactionToolInput(item);
  if (input === undefined) return undefined;
  const command = input.cmd;
  const workdir = input.workdir;
  if (
    typeof command !== "string"
    || command.length === 0
    || command.length > MAX_COMMAND_CHARS
    || UNSAFE_COMMAND_CHARACTERS.test(command)
    || (workdir !== undefined && (
      typeof workdir !== "string"
      || workdir.length === 0
      || workdir.length > MAX_SKILL_PATH_CHARS
      || UNSAFE_DISPLAY_CHARACTERS.test(workdir)
    ))
  ) return undefined;
  return workdir === undefined
    ? { callId: item.callId, command }
    : { callId: item.callId, command, workdir };
}

export function readSkillsFromCodexCommand(
  input: CodexExecCommand,
  catalog: CodexSkillCatalog,
  nesting = 0,
): CatalogSkill[] {
  if (nesting > MAX_SHELL_NESTING) return [];
  const segments = restrictedShellSegments(input.command, catalog.platform);
  if (segments === undefined) return [];
  const normalizedWorkdir = normalizedAbsoluteSkillPath(input.workdir);
  let workdir = normalizedWorkdir?.platform === catalog.platform
    ? normalizedWorkdir
    : undefined;
  const observed: CatalogSkill[] = [];
  let previousOperator: ShellOperator | null = null;
  let previousWasSupported = false;

  for (const segment of segments) {
    const command = executableCommand(segment.words);
    if (command === undefined) {
      previousOperator = segment.next;
      previousWasSupported = false;
      continue;
    }
    const executable = trustedExecutableName(command.executable, catalog.platform);
    if (executable === undefined) {
      previousOperator = segment.next;
      previousWasSupported = false;
      continue;
    }
    if (previousOperator === "||") return [];
    if (previousOperator === "&&" && !previousWasSupported) {
      previousOperator = segment.next;
      previousWasSupported = false;
      continue;
    }
    if (executable === "cd") {
      const nextWorkdir = cdTarget(command.args, workdir, catalog.platform);
      if (
        nextWorkdir !== undefined
        && (segment.next === "&&" || segment.next === ";" || segment.next === "\n")
      ) workdir = nextWorkdir;
      previousOperator = segment.next;
      previousWasSupported = nextWorkdir !== undefined;
      continue;
    }
    if (
      catalog.platform === "posix"
      && (executable === "bash" || executable === "zsh" || executable === "sh")
      && command.args.length >= 2
      && /^-[^-]*c[^-]*$/u.test(command.args[0])
    ) {
      observed.push(...readSkillsFromCodexCommand(
        {
          callId: input.callId,
          command: command.args[1],
          ...(workdir === undefined ? {} : { workdir: workdir.value }),
        },
        catalog,
        nesting + 1,
      ));
      previousOperator = segment.next;
      previousWasSupported = false;
      continue;
    }
    const paths = readerPaths(executable, command.args, catalog.platform);
    if (paths === undefined) {
      previousOperator = segment.next;
      previousWasSupported = false;
      continue;
    }
    for (const path of paths) {
      const resolved = resolvedSkillPath(path, workdir);
      const skill = resolved === undefined
        ? undefined
        : catalog.byPath.get(resolved.key);
      if (skill !== undefined) observed.push(skill);
    }
    previousOperator = segment.next;
    previousWasSupported = true;
  }
  return observed;
}

function readerPaths(
  executable: string,
  args: string[],
  platform: PathPlatform,
): string[] | undefined {
  switch (executable) {
    case "cat":
    case "more":
      return ordinaryFileOperands(args, NO_VALUE_FLAGS);
    case "bat":
    case "batcat":
      return ordinaryFileOperands(args, BAT_VALUE_FLAGS);
    case "head":
    case "tail":
      return ordinaryFileOperands(args, HEAD_TAIL_VALUE_FLAGS);
    case "less":
      return ordinaryFileOperands(args, LESS_VALUE_FLAGS);
    case "nl":
      return ordinaryFileOperands(args, NL_VALUE_FLAGS);
    case "sed":
      return sedFileOperands(args);
    case "awk":
      return ordinaryFileOperands(args, AWK_VALUE_FLAGS).slice(1);
    case "get-content":
    case "gc":
    case "type":
      return platform === "windows" ? powershellFileOperands(args) : [];
    default:
      return undefined;
  }
}

function ordinaryFileOperands(
  args: string[],
  valueFlags: ReadonlySet<string>,
): string[] {
  const files: string[] = [];
  let optionsEnded = false;
  for (let index = 0; index < args.length; index += 1) {
    const argument = args[index];
    if (!optionsEnded && argument === "--") {
      optionsEnded = true;
      continue;
    }
    if (!optionsEnded && valueFlags.has(argument)) {
      index += 1;
      continue;
    }
    if (!optionsEnded && argument.startsWith("-")) continue;
    files.push(argument);
  }
  return files;
}

function sedFileOperands(args: string[]): string[] {
  const files: string[] = [];
  let explicitProgram = false;
  let implicitProgramConsumed = false;
  let optionsEnded = false;
  for (let index = 0; index < args.length; index += 1) {
    const argument = args[index];
    if (!optionsEnded && argument === "--") {
      optionsEnded = true;
      continue;
    }
    if (!optionsEnded && ["-e", "--expression", "-f", "--file"].includes(argument)) {
      explicitProgram = true;
      index += 1;
      continue;
    }
    if (!optionsEnded && (
      argument.startsWith("-e")
      || argument.startsWith("--expression=")
      || argument.startsWith("-f")
      || argument.startsWith("--file=")
    )) {
      explicitProgram = true;
      continue;
    }
    if (!optionsEnded && argument.startsWith("-")) continue;
    if (!explicitProgram && !implicitProgramConsumed) {
      implicitProgramConsumed = true;
      continue;
    }
    files.push(argument);
  }
  return files;
}

function powershellFileOperands(args: string[]): string[] {
  const files: string[] = [];
  for (let index = 0; index < args.length; index += 1) {
    const argument = args[index];
    if (/^-(?:Path|LiteralPath)$/iu.test(argument)) {
      const path = args[index + 1];
      if (path !== undefined) files.push(path);
      index += 1;
      continue;
    }
    if (!argument.startsWith("-")) files.push(argument);
  }
  return files;
}

function cdTarget(
  args: string[],
  workdir: NormalizedSkillPath | undefined,
  platform: PathPlatform,
): NormalizedSkillPath | undefined {
  const operands = args.filter(
    (argument) => argument !== "--" && !argument.startsWith("-"),
  );
  const target = operands.at(-1);
  const resolved = target === undefined
    ? undefined
    : resolvedSkillPath(target, workdir);
  return resolved?.platform === platform ? resolved : undefined;
}
