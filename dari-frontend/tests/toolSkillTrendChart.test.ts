import { expect, test } from "bun:test";

import {
  buildSkillActivityTrendRows,
  buildStackedSkillTrendRows,
} from "../src/routes/observability/toolSkillTrendData";

test("aggregates use and file-read evidence across selected skills", () => {
  const startMs = Date.parse("2026-08-25T00:00:00Z");
  const result = buildStackedSkillTrendRows(
    [
      {
        bucket_start: "2026-08-25T00:00:10Z",
        capability_id: "skill-a",
        observed_name: "Skill A",
        uses: 2,
        file_reads: 1,
      },
      {
        bucket_start: "2026-08-25T00:00:30Z",
        capability_id: "skill-b",
        observed_name: "Skill B",
        uses: 3,
        file_reads: 4,
      },
      {
        bucket_start: "2026-08-25T00:00:45Z",
        capability_id: "skill-c",
        observed_name: "Skill C",
        uses: 100,
        file_reads: 100,
      },
      {
        bucket_start: "2026-08-24T23:59:00Z",
        capability_id: "skill-a",
        observed_name: "Skill A",
        uses: 100,
        file_reads: 100,
      },
    ],
    ["skill-a", "skill-b"],
    { startMs, endMs: startMs + 2 * 60_000 },
  );

  expect(result.rows[0]?.skill_uses).toBe(5);
  expect(result.rows[0]?.skill_file_reads).toBe(5);
  expect(result.totalOccurrences).toBe(10);
});

test("keeps the all-skills aggregate independent of selected comparisons", () => {
  const startMs = Date.parse("2026-08-25T00:00:00Z");
  const result = buildSkillActivityTrendRows(
    [
      {
        bucket_start: "2026-08-25T00:00:00Z",
        uses: 12,
        file_reads: 7,
      },
    ],
    [
      {
        bucket_start: "2026-08-25T00:00:10Z",
        capability_id: "skill-a",
        observed_name: "Skill A",
        uses: 2,
        file_reads: 1,
      },
      {
        bucket_start: "2026-08-25T00:00:20Z",
        capability_id: "skill-b",
        observed_name: "Skill B",
        uses: 10,
        file_reads: 6,
      },
    ],
    ["skill-a"],
    true,
    { startMs, endMs: startMs + 2 * 60_000 },
  );

  expect(result.rows[0]?.all_skill_uses).toBe(12);
  expect(result.rows[0]?.all_skill_file_reads).toBe(7);
  expect(result.rows[0]?.skill_0).toBe(3);
  expect(result.rows[0]?.skill_0_uses).toBe(2);
  expect(result.rows[0]?.skill_0_file_reads).toBe(1);
  expect(result.individualSeries.map((series) => series.id)).toEqual([
    "skill-a",
  ]);
  expect(result.hasActivity).toBe(true);
});

test("omits aggregate activity when all skills is toggled off", () => {
  const startMs = Date.parse("2026-08-25T00:00:00Z");
  const result = buildSkillActivityTrendRows(
    [
      {
        bucket_start: "2026-08-25T00:00:00Z",
        uses: 12,
        file_reads: 7,
      },
    ],
    [],
    [],
    false,
    { startMs, endMs: startMs + 2 * 60_000 },
  );

  expect(result.rows[0]?.all_skill_uses).toBe(0);
  expect(result.rows[0]?.all_skill_file_reads).toBe(0);
  expect(result.hasActivity).toBe(false);
});
