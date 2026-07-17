import { describe, expect, it } from "vitest";
import { booleanFlag, numberFlag, parseCli, requiredStringFlag, stringFlag, stringListFlag, stringValueFlag } from "./args.js";

describe("parseCli", () => {
  it("parses commands, positionals, booleans, values, inline values, and repeated flags", () => {
    const parsed = parseCli([
      "collect",
      "pos1",
      "--dry-run",
      "--name",
      "first",
      "--name=second",
      "--list",
      "a,b",
      "--list=c",
      "pos2",
    ]);

    expect(parsed.command).toBe("collect");
    expect(parsed.positionals).toEqual(["pos1", "pos2"]);
    expect(parsed.flags).toEqual({
      "dry-run": true,
      name: ["first", "second"],
      list: ["a,b", "c"],
    });
  });

  it("ignores undefined argv entries", () => {
    expect(parseCli(["cmd", undefined as unknown as string, "pos"]).positionals).toEqual(["pos"]);
  });

  it("requires a command", () => {
    expect(() => parseCli([])).toThrow("Missing command");
  });
});

describe("flag helpers", () => {
  it("returns strings, fallbacks, and the last repeated value", () => {
    const flags = parseCli(["cmd", "--name", "one", "--name", "two", "--enabled", "--disabled=false"]).flags;
    expect(stringFlag(flags, "name")).toBe("two");
    expect(stringFlag(flags, "missing", "fallback")).toBe("fallback");
    expect(stringFlag(flags, "enabled")).toBe("true");
    expect(stringFlag(flags, "disabled")).toBe("false");
    expect(stringFlag({ direct: false }, "direct")).toBe("false");
    expect(requiredStringFlag(flags, "name")).toBe("two");
    expect(() => requiredStringFlag(flags, "missing")).toThrow("Missing --missing");
  });

  it("requires explicit values for string value flags", () => {
    const flags = parseCli(["cmd", "--name", "one", "--bare", "--repeat", "first", "--repeat=second"]).flags;
    expect(stringValueFlag(flags, "name")).toBe("one");
    expect(stringValueFlag(flags, "repeat")).toBe("second");
    expect(stringValueFlag(flags, "missing")).toBeUndefined();
    expect(() => stringValueFlag(flags, "bare")).toThrow("--bare requires a value");
  });

  it("parses string lists from repeated and comma-separated values", () => {
    const flags = parseCli(["cmd", "--item", "a,b", "--item", "c", "--item", "  "]).flags;
    expect(stringListFlag({ item: "one,two" }, "item")).toEqual(["one", "two"]);
    expect(stringListFlag(flags, "item")).toEqual(["a", "b", "c"]);
    expect(stringListFlag(flags, "missing")).toEqual([]);
  });

  it("parses numbers with fallbacks and errors", () => {
    const flags = parseCli(["cmd", "--count", "42", "--bad", "nan"]).flags;
    expect(numberFlag(flags, "count")).toBe(42);
    expect(numberFlag(flags, "missing", 7)).toBe(7);
    expect(numberFlag(flags, "missing")).toBeUndefined();
    expect(() => numberFlag(flags, "bad")).toThrow("--bad must be a number");
  });

  it("parses boolean variants", () => {
    const flags = parseCli(["cmd", "--yes", "--no=false", "--zero=0", "--word=no", "--many", "a", "--many", "b"]).flags;
    expect(booleanFlag(flags, "missing")).toBe(false);
    expect(booleanFlag({ direct: false }, "direct")).toBe(false);
    expect(booleanFlag(flags, "yes")).toBe(true);
    expect(booleanFlag(flags, "no")).toBe(false);
    expect(booleanFlag(flags, "zero")).toBe(false);
    expect(booleanFlag(flags, "word")).toBe(false);
    expect(booleanFlag(flags, "many")).toBe(true);
  });
});
