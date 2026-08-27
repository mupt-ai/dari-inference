import { expect, test } from "bun:test";

import {
  ALL_TOOL_SKILL_SERIES_ID,
  buildSkillActivityTrendRows,
  buildStackedSkillTrendRows,
  buildToolSkillCompositionTrendRows,
  buildToolSkillComparisonTrendRows,
  OTHER_TOOL_SKILL_SERIES_ID,
  sharedSkillActivityAxisMax,
} from "../src/routes/observability/toolSkillTrendData";

test("keeps the all-tools aggregate independent of selected comparisons", () => {
  const startMs = Date.parse("2026-08-25T00:00:00Z");
  const result = buildToolSkillComparisonTrendRows(
    [
      {
        bucket_start: "2026-08-25T00:00:00Z",
        uses: 12,
        file_reads: 0,
      },
    ],
    [
      {
        bucket_start: "2026-08-25T00:00:10Z",
        capability_id: "tool-a",
        observed_name: "Tool A",
        uses: 3,
        file_reads: 0,
      },
      {
        bucket_start: "2026-08-25T00:00:20Z",
        capability_id: "tool-b",
        observed_name: "Tool B",
        uses: 9,
        file_reads: 0,
      },
    ],
    ["tool-a"],
    true,
    { startMs, endMs: startMs + 2 * 60_000 },
    "uses",
  );

  expect(result.series.map((series) => series.id)).toEqual([
    ALL_TOOL_SKILL_SERIES_ID,
    "tool-a",
  ]);
  expect(result.rows[0]?.all_tool_skill_activity).toBe(12);
  expect(result.rows[0]?.series_0).toBe(3);
  expect(result.hasActivity).toBe(true);
});

test("builds an exact all-series composition with an other remainder", () => {
  const startMs = Date.parse("2026-08-25T00:00:00Z");
  const result = buildToolSkillCompositionTrendRows(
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
        uses: 5,
        file_reads: 4,
      },
    ],
    ["skill-a", "skill-b"],
    { startMs, endMs: startMs + 2 * 60_000 },
  );

  expect(result.compositionSeries.map((series) => series.id)).toEqual([
    "skill-a",
    "skill-b",
    OTHER_TOOL_SKILL_SERIES_ID,
  ]);
  expect(result.rows[0]?.other_uses).toBe(5);
  expect(result.rows[0]?.other_file_reads).toBe(2);
  expect(result.rows[0]?.other_activity).toBe(7);
  expect(
    result.compositionSeries.reduce(
      (total, series) => total + Number(result.rows[0]?.[series.key] ?? 0),
      0,
    ),
  ).toBe(result.rows[0]?.all_skill_activity);
});

test("omits the other series when named composition covers the aggregate", () => {
  const startMs = Date.parse("2026-08-25T00:00:00Z");
  const result = buildToolSkillCompositionTrendRows(
    [
      {
        bucket_start: "2026-08-25T00:00:00Z",
        uses: 3,
        file_reads: 1,
      },
    ],
    [
      {
        bucket_start: "2026-08-25T00:00:10Z",
        capability_id: "skill-a",
        observed_name: "Skill A",
        uses: 3,
        file_reads: 1,
      },
    ],
    ["skill-a"],
    { startMs, endMs: startMs + 2 * 60_000 },
  );

  expect(result.compositionSeries.map((series) => series.id)).toEqual([
    "skill-a",
  ]);
});

test("folds hidden composition series into other without changing all", () => {
  const startMs = Date.parse("2026-08-25T00:00:00Z");
  const result = buildToolSkillCompositionTrendRows(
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
        uses: 5,
        file_reads: 4,
      },
    ],
    ["skill-b"],
    { startMs, endMs: startMs + 2 * 60_000 },
  );

  expect(result.compositionSeries.map((series) => series.id)).toEqual([
    "skill-b",
    OTHER_TOOL_SKILL_SERIES_ID,
  ]);
  expect(result.rows[0]?.all_skill_activity).toBe(19);
  expect(result.rows[0]?.other_activity).toBe(10);
  expect(
    result.compositionSeries.reduce(
      (total, series) => total + Number(result.rows[0]?.[series.key] ?? 0),
      0,
    ),
  ).toBe(result.rows[0]?.all_skill_activity);
});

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
  expect(result.rows[0]?.all_skill_activity).toBe(19);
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
  expect(result.rows[0]?.all_skill_activity).toBe(0);
  expect(result.hasActivity).toBe(false);
});

test("shares one padded axis bound across separate skill line charts", () => {
  const startMs = Date.parse("2026-08-25T00:00:00Z");
  const result = buildSkillActivityTrendRows(
    [],
    [
      {
        bucket_start: "2026-08-25T00:00:10Z",
        capability_id: "skill-a",
        observed_name: "Skill A",
        uses: 6,
        file_reads: 2,
      },
      {
        bucket_start: "2026-08-25T00:00:20Z",
        capability_id: "skill-b",
        observed_name: "Skill B",
        uses: 4,
        file_reads: 7,
      },
    ],
    ["skill-a", "skill-b"],
    false,
    { startMs, endMs: startMs + 2 * 60_000 },
  );

  expect(
    sharedSkillActivityAxisMax(
      result.rows,
      result.individualSeries,
      false,
    ),
  ).toBe(8);
});
